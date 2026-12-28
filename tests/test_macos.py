import os
import plistlib
import subprocess

import pytest

from prwatch import cli, launchd, service, systemd
from prwatch.config import Config
from prwatch.notifier import MacNotifier, Notification, NotificationAction, desktop_notifier, mac_command
from prwatch.updates import Install, Updater

DOMAIN = f"gui/{os.getuid()}"


class FakeLaunchctl:
    def __init__(self):
        self.calls = []
        self.loaded = set()
        self.fail = None

    def __call__(self, command, **kwargs):
        args = command[1:]
        self.calls.append(args)
        verb = args[0]
        if verb == self.fail:
            return subprocess.CompletedProcess(command, 5, "", f"{verb} failed\n")
        if verb == "print":
            return subprocess.CompletedProcess(command, 0 if args[1].split("/")[-1] in self.loaded else 113, "", "")
        if verb == "bootout":
            self.loaded.discard(args[1].split("/")[-1])
        if verb == "bootstrap":
            self.loaded.add(args[2].rsplit("/", 1)[-1].removesuffix(".plist"))
        return subprocess.CompletedProcess(command, 0, "", "")

    def verbs(self):
        return [args[0] for args in self.calls if args[0] != "print"]


@pytest.fixture
def launchctl(monkeypatch, tmp_path):
    fake = FakeLaunchctl()
    monkeypatch.setattr(launchd, "UNIT_DIR", tmp_path / "LaunchAgents")
    monkeypatch.setattr(launchd, "LOG_DIR", tmp_path / "Logs")
    monkeypatch.setattr(launchd.subprocess, "run", fake)
    return fake


def agent(name):
    return plistlib.loads((launchd.UNIT_DIR / f"{name}.plist").read_bytes())


def test_agents_run_prwatch_with_the_install_shell_path(tmp_path, monkeypatch):
    monkeypatch.setattr(launchd, "LOG_DIR", tmp_path)
    agents = launchd.render_agents(Config(active_minutes=7), python="/py", path_env="/opt/homebrew/bin:/usr/bin")
    poll, ui = (plistlib.loads(agents[name]) for name in ("prwatch.poll.plist", "prwatch.ui.plist"))
    assert poll["ProgramArguments"] == ["/py", "-m", "prwatch", "poll", "--auto"]
    assert poll["StartInterval"] == 420
    assert poll["EnvironmentVariables"] == {"PATH": "/opt/homebrew/bin:/usr/bin"}
    assert poll["StandardErrorPath"] == str(tmp_path / "poll.log")
    assert ui["ProgramArguments"] == ["/py", "-m", "prwatch", "ui"]
    assert ui["KeepAlive"] == {"SuccessfulExit": False}
    assert ui["RunAtLoad"] is poll["RunAtLoad"] is True


def test_install_loads_both_agents_and_reloads_on_reinstall(launchctl):
    assert launchd.install(Config()) == ["prwatch.poll.plist", "prwatch.ui.plist"]
    assert launchctl.loaded == {"prwatch.poll", "prwatch.ui"}
    assert agent("prwatch.ui")["Label"] == "prwatch.ui"
    launchctl.calls.clear()
    launchd.install(Config())
    assert launchctl.verbs() == ["bootout", "bootstrap", "bootout", "bootstrap"]
    assert launchctl.loaded == {"prwatch.poll", "prwatch.ui"}


def test_install_raises_when_launchctl_refuses(launchctl):
    launchctl.fail = "bootstrap"
    with pytest.raises(subprocess.CalledProcessError):
        launchd.install(Config())


def test_update_timer_rewrites_only_the_poll_agent(launchctl):
    assert launchd.update_timer(Config(active_minutes=9)) is False
    launchd.install(Config())
    launchctl.calls.clear()
    assert launchd.update_timer(Config(active_minutes=9)) is True
    assert agent("prwatch.poll")["StartInterval"] == 540
    assert [args[:2] for args in launchctl.calls if args[0] != "print"] == [
        ["bootout", f"{DOMAIN}/prwatch.poll"],
        ["bootstrap", DOMAIN],
    ]


def test_dashboard_start_stop_restart(launchctl, capsys):
    launchd.install(Config())
    launchctl.calls.clear()
    assert launchd.control_dashboard("stop") == 0
    assert "prwatch.ui" not in launchctl.loaded
    assert launchd.control_dashboard("stop") == 0
    assert launchd.control_dashboard("start") == 0
    assert "prwatch.ui" in launchctl.loaded
    assert launchd.control_dashboard("start") == 0
    assert launchd.control_dashboard("restart") == 0
    assert [args for args in launchctl.calls if args[0] in {"bootout", "bootstrap", "kickstart"}] == [
        ["bootout", f"{DOMAIN}/prwatch.ui"],
        ["bootstrap", DOMAIN, str(launchd.UNIT_DIR / "prwatch.ui.plist")],
        ["kickstart", f"{DOMAIN}/prwatch.ui"],
        ["kickstart", "-k", f"{DOMAIN}/prwatch.ui"],
    ]
    launchctl.fail = "kickstart"
    assert launchd.control_dashboard("restart") == 5
    assert capsys.readouterr().err == "kickstart failed\n"


def test_uninstall_unloads_and_removes_the_agents(launchctl):
    launchd.install(Config())
    launchd.uninstall()
    assert launchctl.loaded == set()
    assert list(launchd.UNIT_DIR.iterdir()) == []


def test_cli_uses_launchd_on_macos(launchctl, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(service.sys, "platform", "darwin")
    config = ["--config", str(tmp_path / "config.toml")]
    assert cli.main([*config, "stop"]) == 1
    launchd.install(Config())
    assert cli.main([*config, "stop"]) == 0
    assert "prwatch.ui" not in launchctl.loaded
    assert "Dashboard stopped" in capsys.readouterr().out


def test_service_follows_the_platform(monkeypatch):
    monkeypatch.setattr(service.sys, "platform", "darwin")
    assert service.current() is launchd
    monkeypatch.setattr(service.sys, "platform", "linux")
    assert service.current() is systemd


def test_update_runs_as_its_own_launchd_job(tmp_path):
    calls = []
    state = {"running": False}

    def run(command):
        calls.append(list(command))
        if command[1] == "bootstrap":
            state["running"] = True
        out = "state = running\n" if state["running"] else ""
        return subprocess.CompletedProcess(command, 0 if command[1] != "print" or state["running"] else 113, out, "")

    updater = Updater(
        Install("uv", "https://github.com/amml-odoo/odoo-pr-watch"),
        tmp_path,
        lambda repo: ["v0.9.0"],
        run=run,
        locate=lambda name: f"/Users/me/.local/bin/{name}",
        current="0.3.0",
        service=launchd,
    )
    updater.status()
    updater._check_thread.join()
    updater.start()
    job = plistlib.loads((tmp_path / "prwatch.update.plist").read_bytes())
    assert job["Label"] == "prwatch.update"
    assert job["ProgramArguments"][:2] == ["/bin/sh", "-c"]
    assert (
        "uv tool install --force git+https://github.com/amml-odoo/odoo-pr-watch@v0.9.0 && "
        in job["ProgramArguments"][2]
    )
    assert calls[-1] == ["launchctl", "bootstrap", DOMAIN, str(tmp_path / "prwatch.update.plist")]
    assert updater.status()["updating"] is True
    state["running"] = False
    assert updater.status()["updating"] is False


NOTE = Notification("❌ acme/shop#1: ci/runbot failing", "ci/runbot failure")


def test_macos_notifications_use_osascript_without_terminal_notifier():
    command = mac_command(NOTE, None)
    assert command[0] == "osascript"
    assert command[-2:] == [NOTE.title, NOTE.body]
    assert "display notification (item 2 of argv) with title (item 1 of argv)" in command


def test_terminal_notifier_opens_the_first_action():
    action = NotificationAction("open", "Open", "https://github.com/acme/shop/pull/1")
    command = mac_command(Notification(NOTE.title, NOTE.body, actions=(action,)), "/opt/homebrew/bin/terminal-notifier")
    assert command == [
        "/opt/homebrew/bin/terminal-notifier",
        "-title",
        NOTE.title,
        "-message",
        NOTE.body,
        "-group",
        "prwatch",
        "-open",
        action.url,
    ]


def test_notifier_follows_the_platform(monkeypatch):
    monkeypatch.setattr("prwatch.notifier.sys.platform", "darwin")
    assert isinstance(desktop_notifier(), MacNotifier)
