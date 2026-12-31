from dataclasses import replace

from factories import START, make_pr, search_node

from prwatch.clock import to_iso, utcnow
from prwatch.github import parse_pull_request
from prwatch.models import Role
from prwatch.terminal import _no_checks


def head_at(store, pr_id="PR_1"):
    return store.con.execute("SELECT head_at FROM prs WHERE id = ?", (pr_id,)).fetchone()["head_at"]


def test_push_time_comes_from_the_last_commit():
    node = search_node()
    node["commits"]["nodes"][0]["commit"]["committedDate"] = "2026-12-17T08:58:00Z"
    assert parse_pull_request(node, Role.AUTHOR, "me").head_at == "2026-12-17T08:58:00Z"


def test_push_time_is_kept_and_raised_to_the_previous_poll_on_a_new_commit(poller, source, store, clock):
    source.authored = [make_pr(head_at="2026-12-17T08:58:00Z")]
    poller.poll()
    assert head_at(store) == "2026-12-17T08:58:00Z"
    clock.advance(minutes=10)
    poller.poll()
    assert head_at(store) == "2026-12-17T08:58:00Z"
    previous_poll = to_iso(clock.now)
    clock.advance(minutes=10)
    source.authored = [make_pr(head_sha="c" * 40, head_at="2026-12-01T00:00:00Z")]
    poller.poll()
    assert head_at(store) == previous_poll


def test_push_time_is_never_before_the_pull_request_was_opened(poller, source, store, clock):
    opened = to_iso(clock.now)
    source.authored = [make_pr(checks=(), head_at="2026-12-01T00:00:00Z", created_at=opened)]
    poller.poll()
    assert head_at(store) == opened
    clock.advance(minutes=10)
    poller.poll()
    assert head_at(store) == opened


def test_push_time_stored_before_the_fix_is_raised_to_the_opening_time(poller, source, store, clock):
    source.authored = [make_pr(head_at="2026-12-01T00:00:00Z", created_at="")]
    poller.poll()
    assert head_at(store) == "2026-12-01T00:00:00Z"
    source.authored = [make_pr(head_at="2026-12-01T00:00:00Z", created_at="2026-12-17T08:00:00Z")]
    poller.poll()
    assert head_at(store) == "2026-12-17T08:00:00Z"


def test_polls_quickly_while_a_fresh_push_has_no_checks(poller, source, clock):
    source.authored = [make_pr(checks=(), head_at=to_iso(START))]
    poller.poll()
    clock.advance(minutes=5)
    assert poller.due() == (True, "waiting for checks after a push")
    clock.advance(minutes=30)
    assert poller.due() == (True, "idle interval reached")
    poller.poll()
    clock.advance(minutes=5)
    assert poller.due()[0] is False


def test_dashboard_rows_carry_the_push_time(poller, source, store):
    source.authored = [replace(make_pr(), head_at="2026-12-17T08:58:00Z")]
    poller.poll()
    assert store.open_pull_requests()[0]["head_at"] == "2026-12-17T08:58:00Z"


def test_terminal_waits_then_flags_missing_checks():
    assert "no checks" in _no_checks({"head_at": None})
    assert "waiting for checks" in _no_checks({"head_at": to_iso(utcnow())})
    assert "no checks reported" in _no_checks({"head_at": "2020-01-01T00:00:00Z"})
