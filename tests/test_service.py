import subprocess

import pytest

from prwatch import cli, service, systemd


class Systemctl:
    def __init__(self):
        self.calls = []
        self.returncode = 0

    def __call__(self, command, check):
        self.calls.append(command)
        return subprocess.CompletedProcess(command, self.returncode)


@pytest.fixture
def systemctl(monkeypatch, tmp_path):
    fake = Systemctl()
    monkeypatch.setattr(service.sys, "platform", "linux")
    monkeypatch.setattr(systemd, "UNIT_DIR", tmp_path / "units")
    monkeypatch.setattr(systemd.subprocess, "run", fake)
    return fake


@pytest.fixture
def installed(systemctl):
    systemd.UNIT_DIR.mkdir()
    (systemd.UNIT_DIR / systemd.UI_SERVICE).write_text("")
    return systemctl


def run_cli(tmp_path, command):
    return cli.main(["--config", str(tmp_path / "config.toml"), command])


@pytest.mark.parametrize(
    ("command", "message"),
    [("start", "Dashboard started"), ("stop", "Dashboard stopped"), ("restart", "Dashboard restarted")],
)
def test_controls_only_the_dashboard_service(installed, tmp_path, capsys, command, message):
    assert run_cli(tmp_path, command) == 0
    assert installed.calls == [["systemctl", "--user", command, "prwatch-ui.service"]]
    assert capsys.readouterr().out.startswith(message)


def test_start_prints_the_dashboard_url(installed, tmp_path, capsys):
    run_cli(tmp_path, "start")
    assert "http://127.0.0.1:8765/" in capsys.readouterr().out


def test_refuses_when_not_installed(systemctl, tmp_path, capsys):
    assert run_cli(tmp_path, "stop") == 1
    assert systemctl.calls == []
    assert "prwatch install" in capsys.readouterr().err


def test_passes_systemctl_failure_through(installed, tmp_path, capsys):
    installed.returncode = 5
    assert run_cli(tmp_path, "restart") == 5
    assert capsys.readouterr().out == ""
