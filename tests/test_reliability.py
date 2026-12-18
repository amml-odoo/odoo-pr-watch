import json
import subprocess

import pytest
from factories import START, make_pr

from prwatch.clock import to_iso
from prwatch.dashboard import dashboard
from prwatch.github import GitHubClient, GitHubError, RateLimitError
from prwatch.poller import FAILURE_ALERT_AFTER, PollDeferred, backoff_until

RATE_LIMITED = "API rate limit exceeded for user ID 1"


def fail(poller, source, clock, error, minutes=0):
    clock.advance(minutes=minutes)
    source.error = error
    with pytest.raises(GitHubError):
        poller.poll()


def test_rate_limit_waits_longer_after_each_refusal(poller, source, store, clock):
    source.authored = [make_pr()]
    poller.poll()
    fail(poller, source, clock, RATE_LIMITED)
    assert (backoff_until(store) - clock.now).total_seconds() == 120
    due, reason = poller.due()
    assert not due
    assert reason.startswith("GitHub rate limit, next try after ")
    with pytest.raises(PollDeferred):
        poller.poll()
    assert len(store.recent_polls(10)) == 2
    fail(poller, source, clock, RATE_LIMITED, minutes=2)
    assert (backoff_until(store) - clock.now).total_seconds() == 240
    for minutes in (4, 8, 16, 32):
        fail(poller, source, clock, RATE_LIMITED, minutes=minutes)
    assert (backoff_until(store) - clock.now).total_seconds() == 3600


def test_backoff_ends_after_a_success_and_ignores_other_errors(poller, source, store, clock):
    source.authored = [make_pr()]
    fail(poller, source, clock, RATE_LIMITED)
    clock.advance(minutes=10)
    source.error = None
    poller.poll()
    assert backoff_until(store) is None
    fail(poller, source, clock, "Bad credentials")
    assert backoff_until(store) is None
    assert poller.due() == (True, "no recent successful poll")


def test_dashboard_reports_active_backoff(poller, source, store, clock, config):
    fail(poller, source, clock, RATE_LIMITED)
    assert dashboard(store, config, clock.now)["backoff_until"] == to_iso(backoff_until(store))
    clock.advance(minutes=11)
    assert dashboard(store, config, clock.now)["backoff_until"] is None


def test_alerts_once_after_repeated_failures_then_when_polling_again(poller, source, notifier, clock):
    source.authored = [make_pr()]
    poller.poll()
    for _ in range(FAILURE_ALERT_AFTER + 1):
        fail(poller, source, clock, "Bad credentials", minutes=5)
    assert notifier.titles() == ["⚠️ prwatch can't poll GitHub"]
    assert "gh auth status" in notifier.sent[0].body
    assert notifier.sent[0].urgency == "critical"
    source.error = None
    clock.advance(minutes=5)
    poller.poll()
    assert notifier.titles()[-1] == "✅ prwatch is polling again"
    assert "after 4 failed polls" in notifier.sent[-1].body


def test_short_failure_streak_stays_quiet(poller, source, notifier, clock):
    source.authored = [make_pr()]
    poller.poll()
    fail(poller, source, clock, "network down", minutes=5)
    source.error = None
    clock.advance(minutes=5)
    poller.poll()
    assert notifier.titles() == []


def test_rate_limit_alert_explains_the_wait(poller, source, notifier, clock):
    for minutes in (0, 10, 20):
        fail(poller, source, clock, RATE_LIMITED, minutes=minutes)
    assert "limiting requests" in notifier.sent[0].body


def test_poll_trims_history_older_than_90_days(poller, source, store, clock):
    old, kept = make_pr(), make_pr(id="PR_2", number=2)
    source.authored = [old, kept]
    poller.poll()
    store.add_event(to_iso(START), None, "note", "old event")
    source.authored = [kept]
    clock.advance(minutes=30)
    poller.poll()
    assert {row["id"] for row in store.con.execute("SELECT id FROM prs WHERE open = 0")} == {"PR_1"}
    clock.advance(days=91)
    poller.poll()
    assert [row["id"] for row in store.con.execute("SELECT id FROM prs")] == ["PR_2"]
    assert store.con.execute("SELECT COUNT(*) FROM checks WHERE pr_id = 'PR_1'").fetchone()[0] == 0
    assert store.con.execute("SELECT COUNT(*) FROM events WHERE ts < ?", (to_iso(clock.now),)).fetchone()[0] == 0
    assert [poll["ts"] for poll in store.recent_polls(10)] == [to_iso(clock.now)]


def test_prune_keeps_the_last_successful_poll(store):
    store.record_poll("2026-01-01T00:00:00Z", ok=True, pr_count=1)
    store.record_poll("2026-01-02T00:00:00Z", ok=False, error="down")
    store.prune("2026-06-01T00:00:00Z")
    assert store.last_successful_poll_at() == "2026-01-01T00:00:00Z"
    assert len(store.recent_polls(10)) == 1


class PagedClient(GitHubClient):
    def __init__(self, pages):
        super().__init__()
        self.pages = pages
        self.calls = []

    def graphql(self, query, variables=None, *, allow_partial=False):
        self.calls.append((query, variables))
        return self.pages.pop(0)


def page(nodes, cursor=None):
    return {"pageInfo": {"hasNextPage": cursor is not None, "endCursor": cursor}, "nodes": nodes}


def thread(url):
    return {"isResolved": False, "comments": {"nodes": [{"url": url}]}, "latest": {"nodes": []}}


def test_complete_fetches_every_page_of_capped_lists():
    node = {
        "id": "PR_1",
        "reviewThreads": page([thread("t1")], "c1"),
        "history": page([{"commit": {"message": "a"}}], "h1"),
        "commits": {"nodes": [{"commit": {"statusCheckRollup": {"contexts": page([], "x1")}}}]},
    }
    client = PagedClient(
        [
            {"node": {"reviewThreads": page([thread("t2")], "c2")}},
            {"node": {"reviewThreads": page([thread("t3")])}},
            {"node": {"history": page([{"commit": {"message": "b"}}])}},
            {"node": {"commits": {"nodes": [{"commit": {"statusCheckRollup": {"contexts": page([{"x": 1}])}}}]}}},
        ]
    )
    client.complete(node)
    assert [t["comments"]["nodes"][0]["url"] for t in node["reviewThreads"]["nodes"]] == ["t1", "t2", "t3"]
    assert [c["commit"]["message"] for c in node["history"]["nodes"]] == ["a", "b"]
    assert node["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["contexts"]["nodes"] == [{"x": 1}]
    assert [variables for _, variables in client.calls] == [
        {"id": "PR_1", "cursor": "c1"},
        {"id": "PR_1", "cursor": "c2"},
        {"id": "PR_1", "cursor": "h1"},
        {"id": "PR_1", "cursor": "x1"},
    ]
    assert "reviewThreads(first: 100, after: $cursor)" in client.calls[0][0]


def test_complete_skips_lists_that_fit_or_are_missing():
    node = {"id": "PR_1", "reviewThreads": page([]), "history": page([]), "commits": {"nodes": []}}
    client = PagedClient([])
    client.complete(node)
    assert client.calls == []


@pytest.fixture
def gh(monkeypatch):
    def respond(stdout, stderr="", returncode=1):
        def fake_run(command, **kwargs):
            return subprocess.CompletedProcess(command, returncode, stdout=stdout, stderr=stderr)

        monkeypatch.setattr(subprocess, "run", fake_run)

    monkeypatch.setattr("prwatch.github.shutil.which", lambda name: f"/usr/bin/{name}")
    return respond


@pytest.mark.parametrize(
    ("stdout", "stderr", "expected"),
    [
        (
            json.dumps({"data": None, "errors": [{"type": "RATE_LIMITED", "message": "API rate limit exceeded"}]}),
            "",
            RateLimitError,
        ),
        ("", "HTTP 403: You have exceeded a secondary rate limit.", RateLimitError),
        (json.dumps({"data": None, "errors": [{"message": "Bad credentials"}]}), "", GitHubError),
    ],
)
def test_rate_limits_are_recognised(gh, stdout, stderr, expected):
    gh(stdout, stderr)
    with pytest.raises(GitHubError) as raised:
        GitHubClient().graphql("query { viewer { login } }")
    assert type(raised.value) is expected
