import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from importlib import metadata
from pathlib import Path
from typing import Any

from prwatch import __version__
from prwatch.github import GitHubError

log = logging.getLogger(__name__)

PACKAGE = "prwatch"
UPDATE_UNIT = "prwatch-update.service"
CHECK_EVERY_SECONDS = 6 * 3600
LOG_TAIL_LINES = 15
VERSION = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")
GITHUB_URL = re.compile(r"^https://github\.com/(?P<repo>[\w.-]+/[\w.-]+?)(?:\.git)?/?$")
INSTALLERS = {"uv": ("uv", "tool", "install", "--force"), "pipx": ("pipx", "install", "--force")}
TOOL_DIRS = (Path.home() / ".local/bin", Path.home() / ".cargo/bin")

Runner = Callable[[Sequence[str]], subprocess.CompletedProcess[str]]


class UpdateError(RuntimeError):
    pass


def parse_version(text: str | None) -> tuple[int, int, int] | None:
    match = VERSION.match(text or "")
    return (int(match[1]), int(match[2]), int(match[3])) if match else None


def newest(tags: Sequence[str]) -> str | None:
    releases = [tag for tag in tags if parse_version(tag)]
    return max(releases, key=parse_version, default=None)


@dataclass(frozen=True)
class Install:
    kind: str
    url: str | None = None

    @property
    def repo(self) -> str | None:
        match = GITHUB_URL.match(self.url or "")
        return match["repo"] if match else None


def detect_install(dist: metadata.Distribution | None = None, prefix: Path | None = None) -> Install:
    dist = dist or metadata.distribution(PACKAGE)
    prefix = prefix or Path(sys.prefix)
    info = json.loads(dist.read_text("direct_url.json") or "{}")
    url = info.get("url") if "vcs_info" in info else None
    if (prefix / "uv-receipt.toml").exists():
        return Install("uv", url)
    if (prefix / "pipx_metadata.json").exists():
        return Install("pipx", url)
    return Install("other", url)


def locate(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    candidates = (directory / name for directory in TOOL_DIRS)
    return next((str(path) for path in candidates if os.access(path, os.X_OK)), None)


def _run(command: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, capture_output=True, text=True, timeout=30, check=False)


@dataclass
class Updater:
    install: Install
    data_dir: Path
    fetch_tags: Callable[[str], list[str]]
    run: Runner = _run
    locate: Callable[[str], str | None] = locate
    clock: Callable[[], float] = time.monotonic
    current: str = __version__
    _latest: str | None = field(default=None, init=False)
    _checked_at: float | None = field(default=None, init=False)
    _check_thread: threading.Thread | None = field(default=None, init=False, repr=False)
    _started: bool = field(default=False, init=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)

    @property
    def log_path(self) -> Path:
        return self.data_dir / "update.log"

    def status(self) -> dict[str, Any]:
        self._check_if_due()
        latest = self._latest if self._newer(self._latest) else None
        updating = self._updating()
        return {
            "current": self.current,
            "latest": latest.lstrip("v") if latest else None,
            "notes_url": f"https://github.com/{self.install.repo}/releases/tag/{latest}" if latest else None,
            "command": self._manual_command(latest) if latest else None,
            "can_update": bool(latest and self._installer()),
            "updating": updating,
            "error": self._error() if self._started and not updating else None,
        }

    def start(self) -> None:
        with self._lock:
            if self._updating():
                return
            latest = self._latest if self._newer(self._latest) else None
            installer = self._installer()
            if not latest or not installer:
                raise UpdateError("No update can be installed from the dashboard")
            self.data_dir.mkdir(parents=True, exist_ok=True)
            steps = [[*installer, self._target(latest)], [sys.executable, "-m", PACKAGE, "install"]]
            script = f"exec >{shlex.quote(str(self.log_path))} 2>&1; " + " && ".join(map(shlex.join, steps))
            command = ["systemd-run", "--user", f"--unit={UPDATE_UNIT}", "--collect", "--quiet"]
            command += [f"--setenv=PATH={os.environ.get('PATH', '')}", "/bin/sh", "-c", script]
            result = self.run(command)
            if result.returncode:
                raise UpdateError(result.stderr.strip() or "systemd-run could not start the update")
            self._started = True

    def _check_if_due(self) -> None:
        repo = self.install.repo
        due = self._checked_at is None or self.clock() - self._checked_at >= CHECK_EVERY_SECONDS
        if not repo or not due or (self._check_thread and self._check_thread.is_alive()):
            return
        self._checked_at = self.clock()
        self._check_thread = threading.Thread(
            target=self._check, args=(repo,), name="prwatch-update-check", daemon=True
        )
        self._check_thread.start()

    def _check(self, repo: str) -> None:
        try:
            self._latest = newest(self.fetch_tags(repo))
        except GitHubError as exc:
            log.warning("Update check failed: %s", exc)

    def _newer(self, tag: str | None) -> bool:
        latest, current = parse_version(tag), parse_version(self.current)
        return bool(latest and current and latest > current)

    def _installer(self) -> list[str] | None:
        tool = INSTALLERS.get(self.install.kind)
        executable = self.locate(tool[0]) if tool and self.install.url else None
        return [executable, *tool[1:]] if executable else None

    def _target(self, tag: str) -> str:
        return f"git+{self.install.url}@{tag}"

    def _manual_command(self, tag: str) -> str:
        url = self.install.url or "https://github.com/amml-odoo/odoo-pr-watch"
        tool = INSTALLERS.get(self.install.kind, INSTALLERS["uv"])
        return f"{shlex.join([*tool, f'git+{url}@{tag}'])} && prwatch install"

    def _updating(self) -> bool:
        if not self._started:
            return False
        state = self.run(["systemctl", "--user", "is-active", UPDATE_UNIT]).stdout.strip()
        return state in {"active", "activating", "reloading"}

    def _error(self) -> str:
        try:
            lines = self.log_path.read_text(errors="replace").splitlines()
        except OSError:
            return "The update stopped without a log"
        return "\n".join(lines[-LOG_TAIL_LINES:]) or "The update stopped without output"
