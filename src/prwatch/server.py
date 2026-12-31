import json
import logging
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from prwatch import __version__, changelog
from prwatch.clock import to_iso, utcnow
from prwatch.config import Config, ConfigError
from prwatch.dashboard import dashboard
from prwatch.github import GitHubError
from prwatch.poller import NudgeError, Poller
from prwatch.puns import DailyPun
from prwatch.store import Store
from prwatch.updates import UpdateError, Updater

log = logging.getLogger(__name__)

STATIC_DIR = (Path(__file__).parent / "static").resolve()
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
}
MAX_SNOOZE_DAYS = 90
MAX_NUDGE_LENGTH = 2000
NUDGE_PATH = re.compile(r"^/api/prs/(?P<pr_id>[^/]+)/nudge$")
SNOOZE_PATH = re.compile(r"^/api/prs/(?P<pr_id>[^/]+)/snooze$")
IGNORE_PATH = re.compile(r"^/api/prs/(?P<pr_id>[^/]+)/ignored-checks$")
CHANGELOG_SEEN = "changelog_seen"
SETTINGS_PATH = re.compile(r"^/api/config$")


class HttpError(Exception):
    def __init__(self, status: HTTPStatus, message: str, errors: dict[str, str] | None = None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.errors = errors


Handler = Callable[[Store, dict[str, str], dict[str, Any]], Any]


def _ignore_change(previous: Config, current: Config) -> None:
    return None


@dataclass
class App:
    config: Config
    make_poller: Callable[[Config, Store], Poller]
    clock: Callable[[], datetime] = utcnow
    config_path: Path | None = None
    on_config_change: Callable[[Config, Config], None] = _ignore_change
    updater: Updater | None = None
    puns: DailyPun | None = None
    _poll_thread: threading.Thread | None = field(default=None, init=False, repr=False)
    _poll_lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)

    @property
    def polling(self) -> bool:
        thread = self._poll_thread
        return thread is not None and thread.is_alive()

    def routes(self) -> tuple[tuple[str, re.Pattern[str], Handler], ...]:
        return (
            ("GET", re.compile(r"^/api/state$"), self.state),
            ("POST", re.compile(r"^/api/poll$"), self.poll),
            ("POST", re.compile(r"^/api/update$"), self.update),
            ("POST", re.compile(r"^/api/changelog/dismiss$"), self.dismiss_changelog),
            ("GET", SETTINGS_PATH, self.settings),
            ("PUT", SETTINGS_PATH, self.update_settings),
            ("POST", NUDGE_PATH, self.nudge),
            ("PUT", SNOOZE_PATH, self.snooze),
            ("DELETE", SNOOZE_PATH, self.unsnooze),
            ("PUT", IGNORE_PATH, self.ignore_check),
        )

    def state(self, store: Store, params: dict[str, str], body: dict[str, Any]) -> dict[str, Any]:
        version = self.updater.status() if self.updater else {"current": __version__, "latest": None}
        pun = self.puns.current() if self.puns and self.config.daily_pun == "on" else None
        return dashboard(store, self.config, self.clock()) | {
            "polling": self.polling,
            "version": version,
            "pun": pun,
            "changelog": self.unseen_changes(store),
        }

    def unseen_changes(self, store: Store) -> list[dict[str, Any]]:
        releases = changelog.load()
        seen = store.meta(CHANGELOG_SEEN)
        if seen is None:
            seen = changelog.previous(releases, __version__) if store.has_polled() else __version__
            store.set_meta(CHANGELOG_SEEN, seen)
        return changelog.between(releases, seen, __version__)

    def dismiss_changelog(self, store: Store, params: dict[str, str], body: dict[str, Any]) -> dict[str, Any]:
        store.set_meta(CHANGELOG_SEEN, __version__)
        return self.state(store, params, body)

    def update(self, store: Store, params: dict[str, str], body: dict[str, Any]) -> dict[str, Any]:
        if self.updater is None:
            raise HttpError(HTTPStatus.CONFLICT, "Updates are not available in this dashboard")
        try:
            self.updater.start()
        except UpdateError as exc:
            raise HttpError(HTTPStatus.CONFLICT, str(exc)) from exc
        return self.state(store, params, body)

    def poll(self, store: Store, params: dict[str, str], body: dict[str, Any]) -> dict[str, Any]:
        with self._poll_lock:
            if not self.polling:
                self._poll_thread = threading.Thread(target=self._poll_in_background, name="prwatch-poll", daemon=True)
                self._poll_thread.start()
        return {"polling": True}

    def _poll_in_background(self) -> None:
        try:
            with Store(self.config.db_path) as store:
                self.make_poller(self.config, store).poll()
        except GitHubError as exc:
            log.warning("Poll failed: %s", exc)
        except Exception:
            log.exception("Poll crashed")

    def settings(self, store: Store, params: dict[str, str], body: dict[str, Any]) -> dict[str, Any]:
        path = str(self.config_path) if self.config_path else None
        return {"path": path, "fields": self.config.describe()}

    def update_settings(self, store: Store, params: dict[str, str], body: dict[str, Any]) -> dict[str, Any]:
        if self.config_path is None:
            raise HttpError(HTTPStatus.CONFLICT, "This dashboard was started without a config file to save to")
        values = body.get("values")
        if not isinstance(values, dict):
            raise HttpError(HTTPStatus.BAD_REQUEST, "values must be an object")
        described = self.config.describe()
        editable = {item["key"] for item in described if item["editable"]}
        locked = {key: "can only be changed in the config file" for key in values if key not in editable}
        if locked:
            raise HttpError(HTTPStatus.BAD_REQUEST, "Some settings cannot be changed here", locked)
        try:
            config = Config.from_mapping({item["key"]: item["value"] for item in described} | values)
        except ConfigError as exc:
            raise HttpError(HTTPStatus.BAD_REQUEST, "Some settings are invalid", exc.errors) from exc
        config.save(self.config_path)
        previous, self.config = self.config, config
        self.on_config_change(previous, config)
        return self.settings(store, params, body)

    def nudge(self, store: Store, params: dict[str, str], body: dict[str, Any]) -> dict[str, Any]:
        login, text = body.get("login"), body.get("body")
        if not isinstance(login, str) or not login:
            raise HttpError(HTTPStatus.BAD_REQUEST, "login is required")
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_NUDGE_LENGTH:
            raise HttpError(HTTPStatus.BAD_REQUEST, f"body must be 1 to {MAX_NUDGE_LENGTH} characters")
        try:
            url = self.make_poller(self.config, store).nudge(params["pr_id"], login, text.strip())
        except NudgeError as exc:
            raise HttpError(HTTPStatus.BAD_REQUEST, str(exc)) from exc
        return {"url": url, "state": self.state(store, params, body)}

    def snooze(self, store: Store, params: dict[str, str], body: dict[str, Any]) -> dict[str, Any]:
        days = body.get("days")
        valid = days is None or (isinstance(days, int) and not isinstance(days, bool) and 1 <= days <= MAX_SNOOZE_DAYS)
        if not valid:
            raise HttpError(HTTPStatus.BAD_REQUEST, f"days must be null or an integer from 1 to {MAX_SNOOZE_DAYS}")
        now = self.clock()
        until = to_iso(now + timedelta(days=days)) if days else None
        if not store.snooze(params["pr_id"], until, to_iso(now)):
            raise HttpError(HTTPStatus.NOT_FOUND, "No open pull request with this id")
        return self.state(store, params, body)

    def ignore_check(self, store: Store, params: dict[str, str], body: dict[str, Any]) -> dict[str, Any]:
        name, ignored = body.get("check"), body.get("ignored")
        if not isinstance(name, str) or not name or not isinstance(ignored, bool):
            raise HttpError(HTTPStatus.BAD_REQUEST, "check must be a name and ignored true or false")
        if not store.set_check_ignored(params["pr_id"], name, ignored):
            raise HttpError(HTTPStatus.NOT_FOUND, "No failed check with this name on the pull request's last commit")
        try:
            self.make_poller(self.config, store).share_ignores(params["pr_id"], name, ignored)
        except GitHubError as exc:
            raise HttpError(
                HTTPStatus.BAD_GATEWAY, f"Saved here, but the pull request description could not be updated: {exc}"
            ) from exc
        self.poll(store, params, body)
        return self.state(store, params, body)

    def unsnooze(self, store: Store, params: dict[str, str], body: dict[str, Any]) -> dict[str, Any]:
        store.unsnooze(params["pr_id"])
        return self.state(store, params, body)


class RequestHandler(BaseHTTPRequestHandler):
    server_version = "prwatch"
    app: App

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        if path.startswith("/api/"):
            self._dispatch("GET", path)
        else:
            self._serve_static(path)

    def do_POST(self) -> None:
        self._dispatch("POST", urlsplit(self.path).path)

    def do_PUT(self) -> None:
        self._dispatch("PUT", urlsplit(self.path).path)

    def do_DELETE(self) -> None:
        self._dispatch("DELETE", urlsplit(self.path).path)

    def log_message(self, format: str, *args: Any) -> None:
        log.debug("%s %s", self.address_string(), format % args)

    def _dispatch(self, method: str, path: str) -> None:
        try:
            if method != "GET":
                self._check_origin()
            handler, params = self._route(method, path)
            body = self._read_json() if method in ("POST", "PUT") else {}
            with Store(self.app.config.db_path) as store:
                payload = handler(store, params, body)
            self._send_json(HTTPStatus.OK, payload)
        except HttpError as exc:
            self._send_json(exc.status, {"error": exc.message} | ({"errors": exc.errors} if exc.errors else {}))
        except GitHubError as exc:
            self._send_json(HTTPStatus.BAD_GATEWAY, {"error": str(exc)})
        except Exception:
            log.exception("Unhandled error on %s %s", method, path)
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Internal error, see the server log"})

    def _route(self, method: str, path: str) -> tuple[Handler, dict[str, str]]:
        path_matched = False
        for route_method, pattern, handler in self.app.routes():
            if match := pattern.match(path):
                path_matched = True
                if route_method == method:
                    return handler, {key: unquote(value) for key, value in match.groupdict().items()}
        if path_matched:
            raise HttpError(HTTPStatus.METHOD_NOT_ALLOWED, f"{method} not allowed on {path}")
        raise HttpError(HTTPStatus.NOT_FOUND, f"No route for {path}")

    def _check_origin(self) -> None:
        origin = self.headers.get("Origin")
        if origin and urlsplit(origin).netloc != self.headers.get("Host"):
            raise HttpError(HTTPStatus.FORBIDDEN, "Cross-origin request refused")

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        try:
            body = json.loads(self.rfile.read(length))
        except json.JSONDecodeError as exc:
            raise HttpError(HTTPStatus.BAD_REQUEST, f"Invalid JSON: {exc}") from exc
        if not isinstance(body, dict):
            raise HttpError(HTTPStatus.BAD_REQUEST, "Expected a JSON object")
        return body

    def _send_json(self, status: HTTPStatus, payload: Any) -> None:
        self._send(status, json.dumps(payload).encode(), "application/json")

    def _send(self, status: HTTPStatus, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _serve_static(self, path: str) -> None:
        relative = "index.html" if path == "/" else path.removeprefix("/static/") if path.startswith("/static/") else ""
        target = (STATIC_DIR / relative).resolve()
        if not relative or not target.is_relative_to(STATIC_DIR) or not target.is_file():
            self._send(HTTPStatus.NOT_FOUND, b"Not found", "text/plain; charset=utf-8")
            return
        self._send(HTTPStatus.OK, target.read_bytes(), CONTENT_TYPES.get(target.suffix, "application/octet-stream"))


def make_server(app: App, host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    handler = type("BoundRequestHandler", (RequestHandler,), {"app": app})
    return ThreadingHTTPServer((host, port), handler)
