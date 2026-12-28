from dataclasses import replace

import pytest
from factories import START, check, make_pr

from prwatch.clock import to_iso
from prwatch.dashboard import dashboard
from prwatch.models import CheckState, Reply, Reviewer, ReviewerState
from prwatch.rules import CHANGE_LOG_SIZE, classify, describe_changes, snapshot

RUNNING = (check("ci/runbot", CheckState.PENDING), check("ci/security", CheckState.SUCCESS))
FAILED = (check("ci/runbot", CheckState.FAILURE), check("ci/security", CheckState.SUCCESS))
PASSED = (check("ci/runbot", CheckState.SUCCESS), check("ci/security", CheckState.SUCCESS))
WAITING = (Reviewer("alice", ReviewerState.REQUESTED),)
BASE = make_pr(checks=RUNNING, reviewers=WAITING)


def changes(before, after):
    return describe_changes(snapshot(before, classify(before)), snapshot(after, classify(after)))


@pytest.mark.parametrize(
    ("after", "expected"),
    [
        (replace(BASE, head_sha="c" * 40), ["commits"]),
        (replace(BASE, checks=FAILED), []),
        (replace(BASE, checks=PASSED), []),
        (replace(BASE, mergeable="CONFLICTING"), ["conflict"]),
        (replace(BASE, reviewers=(Reviewer("alice", ReviewerState.APPROVED),)), ["approved"]),
        (replace(BASE, reviewers=(Reviewer("alice", ReviewerState.CHANGES),)), ["changes_requested"]),
        (replace(BASE, reviewers=(*WAITING, Reviewer("bob", ReviewerState.REQUESTED))), []),
        (replace(BASE, awaiting_reply=Reply("alice", "2026-12-17T10:00:00Z", "https://c/1")), ["comment"]),
        (replace(BASE, unresolved_threads=2), ["comment"]),
        (replace(BASE, head_sha="c" * 40, checks=FAILED), ["commits"]),
    ],
)
def test_each_change_gets_its_kind(after, expected):
    assert changes(BASE, after) == expected


def test_resolving_is_reported_too():
    before = replace(BASE, mergeable="CONFLICTING", unresolved_threads=2)
    assert changes(before, BASE) == ["conflict_resolved", "threads_resolved"]


def test_check_results_do_not_count_as_moved():
    before = replace(BASE, checks=PASSED)
    assert changes(before, replace(before, checks=FAILED)) == []


def test_a_move_with_no_other_reason_is_reported_as_moved():
    before = replace(BASE, checks=PASSED)
    assert changes(before, replace(before, reviewers=())) == ["moved"]


def test_poller_logs_what_changed_at_each_update(poller, source, store, clock):
    source.authored = [BASE]
    poller.poll()
    assert store.open_pull_requests()[0]["change_log"] == []
    clock.advance(minutes=5)
    source.authored = [replace(BASE, title="Renamed")]
    poller.poll()
    assert store.open_pull_requests()[0]["change_log"] == []
    clock.advance(minutes=5)
    source.authored = [replace(BASE, unresolved_threads=1)]
    poller.poll()
    first = to_iso(clock.now)
    clock.advance(minutes=5)
    source.authored = [replace(BASE, unresolved_threads=1, head_sha="c" * 40)]
    poller.poll()
    assert store.open_pull_requests()[0]["change_log"] == [
        {"at": first, "kinds": ["comment"]},
        {"at": to_iso(clock.now), "kinds": ["commits"]},
    ]


def test_check_results_and_new_reviewers_leave_the_pull_request_unchanged(poller, source, store, clock):
    source.authored = [BASE]
    poller.poll()
    clock.advance(minutes=5)
    source.authored = [replace(BASE, checks=FAILED, reviewers=(*WAITING, Reviewer("bob", ReviewerState.REQUESTED)))]
    poller.poll()
    pr = store.open_pull_requests()[0]
    assert (pr["changed_at"], pr["change_log"], pr["action"]) == (to_iso(START), [], "failing")


def test_change_log_keeps_the_latest_entries(poller, source, store, clock):
    source.authored = [BASE]
    poller.poll()
    for number in range(CHANGE_LOG_SIZE + 2):
        clock.advance(minutes=5)
        source.authored = [replace(BASE, unresolved_threads=number + 1)]
        poller.poll()
    log = store.open_pull_requests()[0]["change_log"]
    assert len(log) == CHANGE_LOG_SIZE
    assert log[-1]["at"] == to_iso(clock.now)


def test_dashboard_state_carries_the_change_log(poller, source, store, config, clock):
    source.authored = [BASE]
    poller.poll()
    clock.advance(minutes=5)
    source.authored = [replace(BASE, mergeable="CONFLICTING")]
    poller.poll()
    pr = dashboard(store, config, clock.now)["prs"][0]
    assert pr["change_log"] == [{"at": to_iso(clock.now), "kinds": ["conflict"]}]
    assert pr["changed_at"] > to_iso(START)
