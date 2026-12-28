import argparse
import logging
import subprocess
import sys
import threading
import tomllib
import webbrowser
from pathlib import Path

from prwatch import __version__, service
from prwatch.clock import utcnow
from prwatch.config import CONFIG_PATH, Config
from prwatch.dashboard import dashboard
from prwatch.github import GitHubClient, GitHubError
from prwatch.notifier import NullNotifier, desktop_notifier
from prwatch.poller import Poller
from prwatch.puns import DailyPun
from prwatch.server import App, make_server
from prwatch.store import Store
from prwatch.terminal import render_status
from prwatch.updates import Updater, detect_install


def build_poller(config: Config, store: Store, *, silent: bool = False) -> Poller:
    return Poller(config, store, GitHubClient(), NullNotifier() if silent else desktop_notifier())


def cmd_poll(config: Config, args: argparse.Namespace) -> int:
    with Store(config.db_path) as store:
        poller = build_poller(config, store, silent=args.silent)
        if args.auto:
            due, reason = poller.due()
            if not due:
                print(f"Skipped: {reason}")
                return 0
        try:
            result = poller.poll()
        except GitHubError as exc:
            print(f"Poll failed: {exc}", file=sys.stderr)
            return 1
    print(f"{result.open} open, {result.finished} checks finished, {result.closed} closed")
    return 0


def cmd_status(config: Config, args: argparse.Namespace) -> int:
    with Store(config.db_path) as store:
        print(render_status(dashboard(store, config, utcnow())))
    return 0


def reschedule(previous: Config, current: Config) -> None:
    if previous.active_minutes == current.active_minutes:
        return
    try:
        service.current().update_timer(current)
    except (OSError, subprocess.CalledProcessError) as exc:
        logging.getLogger(__name__).warning("Could not update the poll timer: %s", exc)


def cmd_ui(config: Config, args: argparse.Namespace) -> int:
    updater = Updater(detect_install(), config.db_path.parent, GitHubClient().tags)
    puns = DailyPun(config.db_path.parent / "pun.json")
    app = App(config, build_poller, config_path=args.config, on_config_change=reschedule, updater=updater, puns=puns)
    server = make_server(app, port=args.port or config.port)
    url = f"http://127.0.0.1:{server.server_port}/"
    print(f"prwatch dashboard on {url}", flush=True)
    if args.open:
        threading.Timer(0.5, webbrowser.open, (url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def cmd_install(config: Config, args: argparse.Namespace) -> int:
    backend = service.current()
    units = backend.install(config)
    print(f"Installed {', '.join(units)} in {backend.UNIT_DIR}")
    print(f"Polls every {config.active_minutes} min while checks run, every {config.idle_minutes} min otherwise")
    print(f"Dashboard: http://127.0.0.1:{config.port}/")
    return 0


def cmd_uninstall(config: Config, args: argparse.Namespace) -> int:
    service.current().uninstall()
    print(f"Removed the background services. Data kept in {config.db_path.parent}")
    return 0


SERVICE_DONE = {
    "start": "Dashboard started: http://127.0.0.1:{port}/",
    "stop": "Dashboard stopped. Polling and notifications continue; it starts again at login or with prwatch start.",
    "restart": "Dashboard restarted: http://127.0.0.1:{port}/",
}


def cmd_service(config: Config, args: argparse.Namespace) -> int:
    backend = service.current()
    if not backend.dashboard_installed():
        print("The dashboard service is not installed. Run prwatch install first.", file=sys.stderr)
        return 1
    code = backend.control_dashboard(args.command)
    if code == 0:
        print(SERVICE_DONE[args.command].format(port=config.port))
    return code


def cmd_config(config: Config, args: argparse.Namespace) -> int:
    print(f"# {args.config}{'' if args.config.exists() else ' (not created, showing defaults)'}")
    print(config.to_toml(), end="")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="prwatch", description="Watch your GitHub pull requests and their checks")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--config", type=Path, default=CONFIG_PATH, help=f"config file (default: {CONFIG_PATH})")
    parser.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    commands = parser.add_subparsers(dest="command", required=True)

    poll = commands.add_parser("poll", help="fetch pull requests, record checks, notify on changes")
    poll.add_argument("--auto", action="store_true", help="skip when nothing runs and the idle interval is not over")
    poll.add_argument("--silent", action="store_true", help="record without desktop notifications")
    poll.set_defaults(handler=cmd_poll)

    commands.add_parser("status", help="print pull requests grouped by next action").set_defaults(handler=cmd_status)

    ui = commands.add_parser("ui", help="serve the dashboard")
    ui.add_argument("--port", type=int, help="override the configured port")
    ui.add_argument("--open", action="store_true", help="open the dashboard in the browser")
    ui.set_defaults(handler=cmd_ui)

    commands.add_parser("install", help="install the background poller and the dashboard service").set_defaults(
        handler=cmd_install
    )
    commands.add_parser("uninstall", help="remove the background services").set_defaults(handler=cmd_uninstall)
    commands.add_parser("start", help="start the dashboard service").set_defaults(handler=cmd_service)
    commands.add_parser("stop", help="stop the dashboard service; polling continues").set_defaults(handler=cmd_service)
    commands.add_parser("restart", help="restart the dashboard service").set_defaults(handler=cmd_service)
    commands.add_parser("config", help="show the effective configuration").set_defaults(handler=cmd_config)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO, format="%(levelname)s %(name)s: %(message)s"
    )
    try:
        config = Config.load(args.config)
    except (ValueError, TypeError, tomllib.TOMLDecodeError) as exc:
        print(f"Invalid configuration: {exc}", file=sys.stderr)
        return 2
    return args.handler(config, args)
