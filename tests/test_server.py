import json
import threading
import time
import urllib.error
import urllib.request
from dataclasses import replace

import pytest
from factories import check, make_pr

import prwatch
from prwatch.config import Config
from prwatch.models import BackToYou, CheckState, MyReview, Role
from prwatch.poller import Poller
from prwatch.server import App, make_server


def wait_for_poll(base_url):
    deadline = time.monotonic() + 5
    while json.loads(call(f"{base_url}/api/state")[1])["polling"]:
        assert time.monotonic() < deadline, "poll did not finish"
        time.sleep(0.01)


def poll(base_url):
    status, body = call(f"{base_url}/api/poll", "POST")
    wait_for_poll(base_url)
    return status, json.loads(body)


@pytest.fixture
def config_path(tmp_path):
    return tmp_path / "config" / "config.toml"


@pytest.fixture
def changes():
    return []


@pytest.fixture
def base_url(config, source, notifier, clock, config_path, changes):
    source.authored = [make_pr()]
    app = App(
        config,
        lambda current, store: Poller(current, store, source, notifier, clock),
        clock,
        config_path=config_path,
        on_config_change=lambda previous, current: changes.append((previous, current)),
    )
    server = make_server(app, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def call(url, method="GET", body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(request) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def test_serves_dashboard_and_static_files(base_url):
    status, body = call(f"{base_url}/")
    assert status == 200
    assert b"/static/js/main.js" in body
    assert call(f"{base_url}/static/js/views.js")[0] == 200
    assert call(f"{base_url}/static/favicon.svg")[0] == 200
    assert call(f"{base_url}/static/favicon-attention.svg")[0] == 200
    assert call(f"{base_url}/static/../server.py")[0] == 404
    assert call(f"{base_url}/static/%2e%2e/server.py")[0] == 404


def test_poll_then_state(base_url):
    assert poll(base_url) == (200, {"polling": True})
    state = json.loads(call(f"{base_url}/api/state")[1])
    [pr] = state["prs"]
    assert pr["tasks"] == [
        {
            "id": "1234567",
            "commits": ["shop_discount: volume discounts"],
            "url": "https://www.odoo.com/odoo/project.task/1234567",
        }
    ]
    assert pr["reviewers"][0]["login"] == "alice"
    assert [group["key"] for group in state["groups"]][:2] == ["conflict", "failing"]
    assert state["settings"] == {
        "stale_review_days": 3,
        "stale_pr_days": 14,
        "review_queue": True,
        "theme": "auto",
        "layout": "author",
        "review_order": "oldest",
    }


def test_snooze_and_unsnooze(base_url):
    poll(base_url)
    status, body = call(f"{base_url}/api/prs/PR_1/snooze", "PUT", {"days": 3})
    assert status == 200
    assert json.loads(body)["prs"][0]["snooze"] == {"until": "2026-12-20T09:00:00Z"}
    status, body = call(f"{base_url}/api/prs/PR_1/snooze", "DELETE")
    assert json.loads(body)["prs"][0]["snooze"] is None


@pytest.mark.parametrize(
    ("path", "method", "body", "expected"),
    [
        ("/api/prs/PR_1/snooze", "PUT", {"days": 0}, 400),
        ("/api/prs/PR_1/snooze", "PUT", {"days": True}, 400),
        ("/api/prs/unknown/snooze", "PUT", {"days": None}, 404),
        ("/api/prs/PR_1/snooze", "GET", None, 405),
        ("/api/nope", "GET", None, 404),
    ],
)
def test_rejects_invalid_requests(base_url, path, method, body, expected):
    poll(base_url)
    assert call(f"{base_url}{path}", method, body)[0] == expected


def test_refuses_cross_origin_writes(base_url):
    status, _ = call(f"{base_url}/api/poll", "POST", headers={"Origin": "https://evil.example"})
    assert status == 403


def test_settings_lists_fields_and_file(base_url, config_path):
    status, body = call(f"{base_url}/api/config")
    settings = json.loads(body)
    assert status == 200
    assert settings["path"] == str(config_path)
    assert {item["key"] for item in settings["fields"]} >= {"author_query", "active_minutes", "port"}


def test_saving_settings_writes_file_and_applies_them(base_url, config, config_path, changes):
    status, body = call(f"{base_url}/api/config", "PUT", {"values": {"stale_review_days": 7, "active_minutes": 2}})
    assert status == 200
    assert {item["key"]: item["value"] for item in json.loads(body)["fields"]}["stale_review_days"] == 7
    assert Config.load(config_path) == replace(config, stale_review_days=7, active_minutes=2)
    assert json.loads(call(f"{base_url}/api/state")[1])["settings"]["stale_review_days"] == 7
    [(previous, current)] = changes
    assert (previous.active_minutes, current.active_minutes) == (5, 2)


def test_invalid_settings_are_refused_per_field(base_url, config_path, changes):
    status, body = call(f"{base_url}/api/config", "PUT", {"values": {"active_minutes": 0, "port": 9000}})
    assert status == 400
    assert json.loads(body)["errors"] == {"port": "can only be changed in the config file"}
    status, body = call(f"{base_url}/api/config", "PUT", {"values": {"active_minutes": 0}})
    assert (status, json.loads(body)["errors"]) == (400, {"active_minutes": "must be between 1 and 60"})
    assert not config_path.exists()
    assert changes == []


def test_settings_refuse_other_origins(base_url, config_path):
    headers = {"Origin": "https://evil.example", "Content-Type": "application/json"}
    status, _ = call(f"{base_url}/api/config", "PUT", {"values": {"stale_review_days": 7}}, headers)
    assert status == 403
    assert not config_path.exists()


def test_nudge_validates_then_posts(base_url, source):
    poll(base_url)
    status, body = call(f"{base_url}/api/prs/PR_1/nudge", "POST", {"login": "alice", "body": " "})
    assert (status, json.loads(body)["error"]) == (400, "body must be 1 to 2000 characters")
    status, body = call(f"{base_url}/api/prs/PR_1/nudge", "POST", {"login": "zed", "body": "@zed ping"})
    assert (status, json.loads(body)["error"]) == (400, "zed has no pending review on this pull request")
    status, body = call(f"{base_url}/api/prs/PR_1/nudge", "POST", {"login": "alice", "body": "@alice ping"})
    payload = json.loads(body)
    assert status == 200
    assert payload["url"].endswith("#comment-1")
    assert payload["state"]["prs"][0]["nudges"]["alice"]
    assert source.comments == [("PR_1", "@alice ping")]


def test_nudge_refuses_other_origins(base_url, source):
    poll(base_url)
    headers = {"Origin": "https://evil.example", "Content-Type": "application/json"}
    status, _ = call(f"{base_url}/api/prs/PR_1/nudge", "POST", {"login": "alice", "body": "@alice ping"}, headers)
    assert status == 403
    assert source.comments == []


def test_poll_runs_in_the_background_and_only_once(base_url, source):
    release = threading.Event()
    calls = []
    original = source.pull_requests

    def slow(query, role):
        calls.append(query)
        release.wait(5)
        return original(query, role)

    source.pull_requests = slow
    assert call(f"{base_url}/api/poll", "POST")[0] == 200
    assert json.loads(call(f"{base_url}/api/state")[1])["polling"] is True
    assert json.loads(call(f"{base_url}/api/poll", "POST")[1]) == {"polling": True}
    release.set()
    wait_for_poll(base_url)
    assert len(calls) == 4
    assert json.loads(call(f"{base_url}/api/state")[1])["last_poll"]["ok"] == 1


def test_failed_background_poll_is_reported_in_state(base_url, source):
    source.error = "gh: bad credentials"
    poll(base_url)
    last = json.loads(call(f"{base_url}/api/state")[1])["last_poll"]
    assert (last["ok"], last["error"]) == (0, "gh: bad credentials")


def test_state_hides_quiet_reviewed_pull_requests_and_links_changes(base_url, source):
    review = MyReview("1" * 40, "2026-12-16T09:00:00Z")
    source.reviewed = [
        make_pr(id="PR_8", number=8, role=Role.REVIEWED, author="bob", my_review=review, head_sha="1" * 40),
        make_pr(id="PR_9", number=9, role=Role.REVIEWED, author="bob", my_review=review, back_to_you=BackToYou(True)),
    ]
    poll(base_url)
    prs = {pr["id"]: pr for pr in json.loads(call(f"{base_url}/api/state")[1])["prs"]}
    assert set(prs) == {"PR_1", "PR_9"}
    back = prs["PR_9"]
    assert (back["action"], back["back_commits"], back["additions"]) == ("back", True, 0)
    assert back["since_review_url"] == f"https://github.com/acme/shop/pull/1/files/{'1' * 40}..{'a' * 40}"
    assert "review_sha" not in back


def test_state_reports_version_and_update_needs_an_updater(base_url):
    state = json.loads(call(f"{base_url}/api/state")[1])
    assert state["version"]["current"] == prwatch.__version__
    assert state["version"]["latest"] is None
    assert call(f"{base_url}/api/update", "POST")[0] == 409


def test_update_endpoint_starts_the_updater(config, tmp_path):
    started = []

    class FakeUpdater:
        def status(self):
            return {"current": "0.3.0", "latest": "0.4.0", "updating": bool(started)}

        def start(self):
            started.append(True)

    app = App(config, lambda current, store: None, updater=FakeUpdater())
    server = make_server(app, port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_port}"
        status, body = call(f"{url}/api/update", "POST")
        assert status == 200
        assert json.loads(body)["version"]["updating"] is True
        assert started == [True]
        status, _ = call(f"{url}/api/update", "POST", headers={"Origin": "https://evil.example"})
        assert status == 403
    finally:
        server.shutdown()
        server.server_close()


IGNORABLE = (check("ci/security", CheckState.ERROR), check("ci/runbot", CheckState.SUCCESS))


def test_ignore_endpoint_marks_the_check_and_repolls(base_url, source):
    source.authored = [make_pr(checks=IGNORABLE)]
    poll(base_url)
    status, body = call(f"{base_url}/api/prs/PR_1/ignored-checks", "PUT", {"check": "ci/security", "ignored": True})
    assert status == 200
    assert json.loads(body)["polling"] is True
    assert {c["name"]: c["ignored"] for c in json.loads(body)["prs"][0]["checks"]}["ci/security"] is True
    wait_for_poll(base_url)
    [pr] = json.loads(call(f"{base_url}/api/state")[1])["prs"]
    assert pr["action"] == "waiting"
    assert {c["name"]: c["ignored"] for c in pr["checks"]} == {"ci/runbot": False, "ci/security": True}
    assert call(f"{base_url}/api/prs/PR_1/ignored-checks", "PUT", {"check": "ci/security", "ignored": False})[0] == 200
    wait_for_poll(base_url)
    assert json.loads(call(f"{base_url}/api/state")[1])["prs"][0]["action"] == "failing"


@pytest.mark.parametrize(
    ("body", "headers", "expected"),
    [
        ({"check": "ci/runbot", "ignored": True}, None, 404),
        ({"check": "ci/security"}, None, 400),
        ({"check": "", "ignored": True}, None, 400),
        ({"check": "ci/security", "ignored": True}, {"Origin": "https://evil.example"}, 403),
    ],
)
def test_ignore_endpoint_rejects_bad_requests(base_url, source, body, headers, expected):
    source.authored = [make_pr(checks=IGNORABLE)]
    poll(base_url)
    assert call(f"{base_url}/api/prs/PR_1/ignored-checks", "PUT", body, headers)[0] == expected


def test_state_includes_the_pun_unless_turned_off(config, tmp_path):
    class Pun:
        def current(self):
            return {"setup": "s", "punchline": "p", "source": ""}

    app = App(config, lambda current, store: None, puns=Pun())
    from prwatch.store import Store

    with Store(config.db_path) as store:
        assert app.state(store, {}, {})["pun"] == {"setup": "s", "punchline": "p", "source": ""}
        app.config = replace(config, daily_pun="off")
        assert app.state(store, {}, {})["pun"] is None
