import json
import threading
import urllib.error
import urllib.request

import pytest
from factories import make_pr

from prwatch.poller import Poller
from prwatch.server import App, make_server


@pytest.fixture
def base_url(config, source, notifier, clock):
    source.authored = [make_pr()]
    app = App(config, lambda store: Poller(config, store, source, notifier, clock), clock)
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
    status, body = call(f"{base_url}/api/poll", "POST")
    assert (status, json.loads(body)) == (200, {"open": 1, "finished": 0, "closed": 0})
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
    assert state["settings"] == {"stale_review_days": 3, "review_queue": True}


def test_snooze_and_unsnooze(base_url):
    call(f"{base_url}/api/poll", "POST")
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
    call(f"{base_url}/api/poll", "POST")
    assert call(f"{base_url}{path}", method, body)[0] == expected


def test_refuses_cross_origin_writes(base_url):
    status, _ = call(f"{base_url}/api/poll", "POST", headers={"Origin": "https://evil.example"})
    assert status == 403
