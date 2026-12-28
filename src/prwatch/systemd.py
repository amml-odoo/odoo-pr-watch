import os
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from prwatch.config import Config

UNIT_DIR = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "systemd/user"
POLL_SERVICE = "prwatch-poll.service"
POLL_TIMER = "prwatch-poll.timer"
UI_SERVICE = "prwatch-ui.service"
UPDATE_UNIT = "prwatch-update.service"

Runner = Callable[[Sequence[str]], subprocess.CompletedProcess[str]]


def render_units(config: Config, python: str = sys.executable, path_env: str | None = None) -> dict[str, str]:
    path_env = path_env or os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin")
    return {
        POLL_SERVICE: f"""[Unit]
Description=prwatch: poll open GitHub pull requests

[Service]
Type=oneshot
Environment=PATH={path_env}
ExecStart={python} -m prwatch poll --auto
KillMode=process
""",
        POLL_TIMER: f"""[Unit]
Description=prwatch: check pull requests every {config.active_minutes} min while CI runs

[Timer]
OnBootSec=1min
OnUnitActiveSec={config.active_minutes}min
AccuracySec=30s

[Install]
WantedBy=timers.target
""",
        UI_SERVICE: f"""[Unit]
Description=prwatch: local pull request dashboard

[Service]
Environment=PATH={path_env}
ExecStart={python} -m prwatch ui
Restart=on-failure

[Install]
WantedBy=default.target
""",
    }


def _systemctl(*args: str, check: bool = True) -> None:
    subprocess.run(["systemctl", "--user", *args], check=check)


def install(config: Config) -> list[str]:
    UNIT_DIR.mkdir(parents=True, exist_ok=True)
    units = render_units(config)
    for name, content in units.items():
        (UNIT_DIR / name).write_text(content)
    _systemctl("daemon-reload")
    _systemctl("enable", POLL_TIMER, UI_SERVICE)
    _systemctl("restart", POLL_TIMER, UI_SERVICE)
    return list(units)


def update_timer(config: Config) -> bool:
    timer = UNIT_DIR / POLL_TIMER
    if not timer.exists():
        return False
    timer.write_text(render_units(config)[POLL_TIMER])
    _systemctl("daemon-reload")
    _systemctl("restart", POLL_TIMER)
    return True


def dashboard_installed() -> bool:
    return (UNIT_DIR / UI_SERVICE).exists()


def control_dashboard(action: str) -> int:
    return subprocess.run(["systemctl", "--user", action, UI_SERVICE], check=False).returncode


def uninstall() -> None:
    _systemctl("disable", "--now", POLL_TIMER, UI_SERVICE, check=False)
    for name in (POLL_SERVICE, POLL_TIMER, UI_SERVICE):
        (UNIT_DIR / name).unlink(missing_ok=True)
    _systemctl("daemon-reload")


def start_update(script: str, run: Runner, data_dir: Path) -> subprocess.CompletedProcess[str]:
    command = ["systemd-run", "--user", f"--unit={UPDATE_UNIT}", "--collect", "--quiet"]
    command += [f"--setenv=PATH={os.environ.get('PATH', '')}", "/bin/sh", "-c", script]
    return run(command)


def update_running(run: Runner) -> bool:
    state = run(["systemctl", "--user", "is-active", UPDATE_UNIT]).stdout.strip()
    return state in {"active", "activating", "reloading"}
