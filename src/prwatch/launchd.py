import os
import plistlib
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path

from prwatch.config import Config

UNIT_DIR = Path.home() / "Library/LaunchAgents"
LOG_DIR = Path.home() / "Library/Logs/prwatch"
POLL_LABEL = "prwatch.poll"
UI_LABEL = "prwatch.ui"
UPDATE_LABEL = "prwatch.update"
UNLOAD_WAIT_SECONDS = 5

Runner = Callable[[Sequence[str]], subprocess.CompletedProcess[str]]


def _domain() -> str:
    return f"gui/{os.getuid()}"


def _service(label: str) -> str:
    return f"{_domain()}/{label}"


def _plist(label: str) -> Path:
    return UNIT_DIR / f"{label}.plist"


def render_agents(config: Config, python: str = sys.executable, path_env: str | None = None) -> dict[str, bytes]:
    path_env = path_env or os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin")

    def agent(label: str, arguments: list[str], **extra: object) -> bytes:
        log_file = str(LOG_DIR / f"{label.removeprefix('prwatch.')}.log")
        return plistlib.dumps(
            {
                "Label": label,
                "ProgramArguments": [python, "-m", "prwatch", *arguments],
                "EnvironmentVariables": {"PATH": path_env},
                "StandardOutPath": log_file,
                "StandardErrorPath": log_file,
                "RunAtLoad": True,
                **extra,
            }
        )

    return {
        f"{POLL_LABEL}.plist": agent(POLL_LABEL, ["poll", "--auto"], StartInterval=config.active_minutes * 60),
        f"{UI_LABEL}.plist": agent(UI_LABEL, ["ui"], KeepAlive={"SuccessfulExit": False}),
    }


def _launchctl(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True, check=False)


def _loaded(label: str) -> bool:
    return _launchctl("print", _service(label)).returncode == 0


def _unload(label: str) -> int:
    if not _loaded(label):
        return 0
    code = _launchctl("bootout", _service(label)).returncode
    deadline = time.monotonic() + UNLOAD_WAIT_SECONDS
    while _loaded(label) and time.monotonic() < deadline:
        time.sleep(0.1)
    return code


def _load(label: str) -> subprocess.CompletedProcess[str]:
    return _launchctl("bootstrap", _domain(), str(_plist(label)))


def _reload(label: str) -> None:
    _unload(label)
    result = _load(label)
    if result.returncode:
        raise subprocess.CalledProcessError(result.returncode, result.args, result.stdout, result.stderr)


def install(config: Config) -> list[str]:
    UNIT_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    agents = render_agents(config)
    for name, content in agents.items():
        (UNIT_DIR / name).write_bytes(content)
    for label in (POLL_LABEL, UI_LABEL):
        _reload(label)
    return list(agents)


def update_timer(config: Config) -> bool:
    if not _plist(POLL_LABEL).exists():
        return False
    _plist(POLL_LABEL).write_bytes(render_agents(config)[f"{POLL_LABEL}.plist"])
    _reload(POLL_LABEL)
    return True


def dashboard_installed() -> bool:
    return _plist(UI_LABEL).exists()


def control_dashboard(action: str) -> int:
    if action == "stop":
        return _unload(UI_LABEL)
    if _loaded(UI_LABEL):
        result = _launchctl("kickstart", *(["-k"] if action == "restart" else []), _service(UI_LABEL))
    else:
        result = _load(UI_LABEL)
    if result.returncode:
        sys.stderr.write(result.stderr)
    return result.returncode


def uninstall() -> None:
    for label in (POLL_LABEL, UI_LABEL):
        _unload(label)
        _plist(label).unlink(missing_ok=True)


def start_update(script: str, run: Runner, data_dir: Path) -> subprocess.CompletedProcess[str]:
    plist = data_dir / f"{UPDATE_LABEL}.plist"
    job = {
        "Label": UPDATE_LABEL,
        "ProgramArguments": ["/bin/sh", "-c", script],
        "EnvironmentVariables": {"PATH": os.environ.get("PATH", "")},
        "RunAtLoad": True,
    }
    plist.write_bytes(plistlib.dumps(job))
    run(["launchctl", "bootout", _service(UPDATE_LABEL)])
    return run(["launchctl", "bootstrap", _domain(), str(plist)])


def update_running(run: Runner) -> bool:
    result = run(["launchctl", "print", _service(UPDATE_LABEL)])
    return result.returncode == 0 and "state = running" in result.stdout
