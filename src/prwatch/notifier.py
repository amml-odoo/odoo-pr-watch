import json
import logging
import shutil
import subprocess
import sys
import webbrowser
from dataclasses import asdict, dataclass
from typing import Literal, Protocol

log = logging.getLogger(__name__)

Urgency = Literal["low", "normal", "critical"]
ACTION_WAIT_SECONDS = 12 * 3600


@dataclass(frozen=True)
class NotificationAction:
    key: str
    label: str
    url: str


@dataclass(frozen=True)
class Notification:
    title: str
    body: str
    urgency: Urgency = "normal"
    icon: str = "dialog-information"
    actions: tuple[NotificationAction, ...] = ()


class Notifier(Protocol):
    def send(self, notification: Notification) -> None: ...


class NullNotifier:
    def send(self, notification: Notification) -> None:
        log.debug("Notification suppressed: %s", notification.title)


class DesktopNotifier:
    def send(self, notification: Notification) -> None:
        if not shutil.which("notify-send"):
            log.warning("notify-send not found, dropping notification: %s", notification.title)
            return
        if not notification.actions:
            subprocess.run(_command(notification), check=False)
            return
        subprocess.Popen(
            [sys.executable, "-m", "prwatch.notifier", json.dumps(asdict(notification))],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )


def _command(notification: Notification) -> list[str]:
    command = [
        "notify-send",
        "--app-name=prwatch",
        f"--urgency={notification.urgency}",
        f"--icon={notification.icon}",
    ]
    command += [f"--action={action.key}={action.label}" for action in notification.actions]
    return [*command, notification.title, notification.body]


def wait_for_action(notification: Notification, timeout: int = ACTION_WAIT_SECONDS) -> str | None:
    try:
        result = subprocess.run(_command(notification), capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return None
    urls = {action.key: action.url for action in notification.actions}
    url = urls.get(result.stdout.strip())
    if url:
        webbrowser.open(url)
    return url


def main(argv: list[str] | None = None) -> None:
    payload = json.loads((argv if argv is not None else sys.argv[1:])[0])
    actions = tuple(NotificationAction(**action) for action in payload.pop("actions"))
    wait_for_action(Notification(**payload, actions=actions))


if __name__ == "__main__":
    main()
