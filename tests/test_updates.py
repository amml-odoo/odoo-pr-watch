import subprocess
import threading

import pytest

from prwatch import systemd
from prwatch.github import GitHubError
from prwatch.systemd import UPDATE_UNIT
from prwatch.updates import Install, UpdateError, Updater, detect_install, newest, parse_version

REPO_URL = "https://github.com/amml-odoo/odoo-pr-watch"


class FakeDistribution:
    def __init__(self, direct_url):
        self.direct_url = direct_url

    def read_text(self, name):
        assert name == "direct_url.json"
        return self.direct_url


class FakeSystem:
    def __init__(self):
        self.commands = []
        self.unit_state = "inactive"
        self.start_fails = False

    def __call__(self, command):
        self.commands.append(list(command))
        if command[0] == "systemctl":
            return subprocess.CompletedProcess(command, 3, stdout=f"{self.unit_state}\n", stderr="")
        if self.start_fails:
            return subprocess.CompletedProcess(command, 1, stdout="", stderr="Failed to start transient service")
        self.unit_state = "active"
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def system():
    return FakeSystem()


@pytest.fixture
def clock():
    return Clock()


def make_updater(tmp_path, system, clock, tags=("v0.3.0", "v0.4.0", "nightly"), kind="uv", url=REPO_URL):
    fetched = []

    def fetch_tags(repo):
        fetched.append(repo)
        if isinstance(tags, Exception):
            raise tags
        return list(tags)

    updater = Updater(
        Install(kind, url),
        tmp_path,
        fetch_tags,
        run=system,
        locate=lambda name: f"/home/me/.local/bin/{name}",
        clock=clock,
        current="0.3.0",
        service=systemd,
    )
    updater.fetched = fetched
    return updater


def checked_status(updater):
    updater.status()
    updater._check_thread.join()
    return updater.status()


def test_parse_and_pick_newest_version():
    assert parse_version("v1.10.2") == (1, 10, 2)
    assert parse_version("0.3.0") == (0, 3, 0)
    assert parse_version("nightly") is None
    assert newest(["v0.9.0", "v0.10.0", "latest", "v0.2.1"]) == "v0.10.0"
    assert newest(["latest"]) is None


@pytest.mark.parametrize(
    ("direct_url", "receipt", "expected"),
    [
        (
            '{"url": "https://github.com/amml-odoo/odoo-pr-watch", "vcs_info": {"vcs": "git"}}',
            "uv-receipt.toml",
            Install("uv", REPO_URL),
        ),
        (
            '{"url": "https://github.com/amml-odoo/odoo-pr-watch", "vcs_info": {"vcs": "git"}}',
            "pipx_metadata.json",
            Install("pipx", REPO_URL),
        ),
        ('{"url": "file:///home/me/prwatch", "dir_info": {"editable": true}}', "uv-receipt.toml", Install("uv", None)),
        (None, None, Install("other", None)),
    ],
)
def test_detect_install(tmp_path, direct_url, receipt, expected):
    if receipt:
        (tmp_path / receipt).write_text("")
    assert detect_install(FakeDistribution(direct_url), tmp_path) == expected
    assert Install("uv", f"{REPO_URL}.git").repo == "amml-odoo/odoo-pr-watch"


def test_offers_the_newest_release_once_checked(tmp_path, system, clock):
    updater = make_updater(tmp_path, system, clock)
    assert checked_status(updater) == {
        "current": "0.3.0",
        "latest": "0.4.0",
        "notes_url": f"{REPO_URL}/releases/tag/v0.4.0",
        "command": f"uv tool install --force git+{REPO_URL}@v0.4.0 && prwatch install",
        "can_update": True,
        "updating": False,
        "error": None,
    }
    assert updater.fetched == ["amml-odoo/odoo-pr-watch"]


def test_checks_again_only_after_six_hours(tmp_path, system, clock):
    updater = make_updater(tmp_path, system, clock)
    checked_status(updater)
    clock.now += 3600
    updater.status()
    assert len(updater.fetched) == 1
    clock.now += 6 * 3600
    updater.status()
    updater._check_thread.join()
    assert len(updater.fetched) == 2


@pytest.mark.parametrize("tags", [("v0.3.0", "v0.2.0"), GitHubError("offline")])
def test_no_banner_when_current_or_check_fails(tmp_path, system, clock, tags):
    assert checked_status(make_updater(tmp_path, system, clock, tags=tags))["latest"] is None


def test_source_install_never_checks(tmp_path, system, clock):
    updater = make_updater(tmp_path, system, clock, url=None)
    assert updater.status()["latest"] is None
    assert updater._check_thread is None


def test_other_installers_get_the_manual_command(tmp_path, system, clock):
    status = checked_status(make_updater(tmp_path, system, clock, kind="other"))
    assert status["latest"] == "0.4.0"
    assert status["can_update"] is False
    with pytest.raises(UpdateError):
        make_updater(tmp_path, system, clock, kind="other").start()


def test_start_runs_install_in_its_own_unit(tmp_path, system, clock):
    updater = make_updater(tmp_path, system, clock)
    checked_status(updater)
    updater.start()
    command = system.commands[-1]
    assert command[:6] == ["systemd-run", "--user", f"--unit={UPDATE_UNIT}", "--collect", "--quiet", command[5]]
    assert command[5].startswith("--setenv=PATH=")
    script = command[-1]
    assert script.startswith(f"exec >{tmp_path / 'update.log'} 2>&1; ")
    assert f"/home/me/.local/bin/uv tool install --force git+{REPO_URL}@v0.4.0 && " in script
    assert script.endswith(" -m prwatch install")
    assert updater.status()["updating"] is True
    updater.start()
    assert sum(c[0] == "systemd-run" for c in system.commands) == 1


def test_failed_update_reports_the_log(tmp_path, system, clock):
    updater = make_updater(tmp_path, system, clock)
    checked_status(updater)
    updater.start()
    (tmp_path / "update.log").write_text("Resolving\nerror: network unreachable\n")
    system.unit_state = "inactive"
    status = updater.status()
    assert status["updating"] is False
    assert status["error"] == "Resolving\nerror: network unreachable"


def test_start_failure_raises(tmp_path, system, clock):
    updater = make_updater(tmp_path, system, clock)
    checked_status(updater)
    system.start_fails = True
    with pytest.raises(UpdateError, match="transient service"):
        updater.start()
    assert updater.status()["error"] is None


def test_concurrent_status_calls_check_once(tmp_path, system, clock):
    gate = threading.Event()
    updater = make_updater(tmp_path, system, clock)
    original = updater.fetch_tags
    updater.fetch_tags = lambda repo: (gate.wait(), original(repo))[1]
    for _ in range(5):
        updater.status()
    gate.set()
    updater._check_thread.join()
    assert len(updater.fetched) == 1
