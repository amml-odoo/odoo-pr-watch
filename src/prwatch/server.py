import json
import logging
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from prwatch.clock import to_iso, utcnow
from prwatch.config import Config
from prwatch.dashboard import dashboard
from prwatch.github import GitHubError
from prwatch.poller import Poller
from prwatch.store import Store

log = logging.getLogger(__name__)

STATIC_DIR = (Path(__file__).parent / "static").resolve()
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
}
MAX_SNOOZE_DAYS = 90
SNOOZE_PATH = re.compile(r"^/api/prs/(?P<pr_id>[^/]+)/snooze$")


class HttpError(Exception):
    def __init__(self, status: HTTPStatus, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


Handler = Callable[[Store, dict[str, str], dict[str, Any]], Any]


@dataclass
class App:
    config: Config
    make_poller: Callable[[Store], Poller]
    clock: Callable[[], datetime] = utcnow

    def routes(self) -> tuple[tuple[str, re.Pattern[str], Handler], ...]:
        return (
            ("GET", re.compile(r"^/api/state$"), self.state),
            ("POST", re.compile(r"^/api/poll$"), self.poll),
            ("PUT", SNOOZE_PATH, self.snooze),
            ("DELETE", SNOOZE_PATH, self.unsnooze),
        )

    def state(self, store: Store, params: dict[str, str], body: dict[str, Any]) -> dict[str, Any]:
        return dashboard(store, self.config, self.clock())

    def poll(self, store: Store, params: dict[str, str], body: dict[str, Any]) -> dict[str, Any]:
        return asdict(self.make_poller(store).poll())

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
            self._send_json(exc.status, {"error": exc.message})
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
