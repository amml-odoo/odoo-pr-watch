from dataclasses import replace

import pytest
from factories import check, make_pr

from prwatch.models import Action, CheckState
from prwatch.rules import classify

FAILING = (check("ci/security", CheckState.ERROR), check("ci/runbot", CheckState.SUCCESS))


def action_of(store, pr_id="PR_1"):
    return store.con.execute("SELECT action FROM prs WHERE id = ?", (pr_id,)).fetchone()["action"]


def test_ignored_failure_does_not_count():
    pr = make_pr(checks=(replace(FAILING[0], ignored=True), FAILING[1]))
    assert pr.failing_checks == ()
    assert classify(pr) is Action.WAITING
    assert classify(make_pr(checks=FAILING)) is Action.FAILING


def test_ignore_moves_the_pull_request_until_the_next_push(poller, source, store, notifier, clock):
    source.authored = [make_pr(checks=FAILING)]
    poller.poll()
    assert action_of(store) == Action.FAILING
    assert store.set_check_ignored("PR_1", "ci/security", True)
    clock.advance(minutes=5)
    poller.poll()
    assert action_of(store) == Action.WAITING
    [security] = [c for c in store.open_pull_requests()[0]["checks"] if c["name"] == "ci/security"]
    assert security["ignored"] is True
    source.authored = [make_pr(checks=FAILING, head_sha="c" * 40)]
    clock.advance(minutes=5)
    poller.poll()
    assert action_of(store) == Action.FAILING
    assert store.ignored_checks("PR_1", "c" * 40) == set()


def test_rerun_failing_again_on_ignored_check_is_not_reported_as_failing(poller, source, store, notifier, clock):
    source.authored = [make_pr(checks=(check("ci/security", CheckState.ERROR),))]
    poller.poll()
    store.set_check_ignored("PR_1", "ci/security", True)
    source.authored = [make_pr(checks=(check("ci/security", CheckState.PENDING),))]
    poller.poll()
    source.authored = [make_pr(checks=(check("ci/security", CheckState.FAILURE),))]
    poller.poll()
    assert notifier.titles()[-1] == "✅ acme/shop#1: checks passed, ignored failures aside"
    assert action_of(store) == Action.WAITING


@pytest.mark.parametrize(
    ("pr_id", "name", "expected"),
    [
        ("PR_1", "ci/security", True),
        ("PR_1", "ci/runbot", False),
        ("PR_1", "ci/unknown", False),
        ("PR_X", "ci/security", False),
    ],
)
def test_only_failed_checks_on_the_last_commit_can_be_ignored(poller, source, store, pr_id, name, expected):
    source.authored = [make_pr(checks=FAILING)]
    poller.poll()
    assert store.set_check_ignored(pr_id, name, True) is expected


def test_unignore_counts_the_failure_again(poller, source, store):
    source.authored = [make_pr(checks=FAILING)]
    poller.poll()
    store.set_check_ignored("PR_1", "ci/security", True)
    poller.poll()
    assert store.set_check_ignored("PR_1", "ci/security", False)
    poller.poll()
    assert action_of(store) == Action.FAILING
