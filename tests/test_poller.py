from dataclasses import replace

import pytest
from factories import check, make_pr

from prwatch.clock import to_iso
from prwatch.github import GitHubError
from prwatch.models import CheckState, Role

RUNNING = (check("ci/runbot", CheckState.PENDING), check("ci/security", CheckState.SUCCESS))
FAILED = (check("ci/runbot", CheckState.FAILURE), check("ci/security", CheckState.SUCCESS))
PASSED = (check("ci/runbot", CheckState.SUCCESS), check("ci/security", CheckState.SUCCESS))


def test_first_poll_registers_silently(poller, source, notifier, store):
    source.authored = [make_pr(checks=FAILED)]
    source.to_review = [make_pr(id="PR_R", role=Role.REVIEWER, number=9)]
    result = poller.poll()
    assert (result.open, result.finished) == (2, 0)
    assert notifier.sent == []
    assert {pr["action"] for pr in store.open_pull_requests()} == {"failing", "to_review"}


def test_assigned_pull_requests_are_treated_like_authored_ones(poller, source, notifier, store):
    mine = make_pr(checks=RUNNING)
    assigned = make_pr(id="PR_A", number=4, author="prra", checks=RUNNING)
    source.authored = [mine]
    source.assigned = [assigned, mine]
    source.to_review = [replace(assigned, role=Role.REVIEWER)]
    assert poller.poll().open == 2
    source.assigned = [replace(assigned, checks=FAILED), mine]
    source.to_review = []
    assert poller.poll().finished == 1
    assert notifier.titles() == ["❌ acme/shop#4: ci/runbot failing"]
    assert {(pr["id"], pr["role"], pr["action"]) for pr in store.open_pull_requests()} == {
        ("PR_1", "author", "running"),
        ("PR_A", "author", "failing"),
    }


def test_finished_check_notifies_with_build_action(poller, source, notifier):
    source.authored = [make_pr(checks=RUNNING)]
    poller.poll()
    source.authored = [make_pr(checks=FAILED)]
    result = poller.poll()
    assert result.finished == 1
    [sent] = notifier.sent
    assert sent.title == "❌ acme/shop#1: ci/runbot failing"
    assert sent.urgency == "critical"
    assert {action.key: action.url for action in sent.actions} == {
        "default": "https://runbot/ci/runbot",
        "build": "https://runbot/ci/runbot",
        "pr": "https://github.com/acme/shop/pull/1",
    }


def test_unchanged_checks_do_not_notify(poller, source, notifier):
    source.authored = [make_pr(checks=PASSED)]
    poller.poll()
    poller.poll()
    assert notifier.sent == []


def test_new_commit_reports_checks_again(poller, source, notifier):
    source.authored = [make_pr(checks=PASSED)]
    poller.poll()
    source.authored = [make_pr(checks=PASSED, head_sha="c" * 40)]
    poller.poll()
    assert notifier.titles() == ["✅ acme/shop#1: all checks passed"]


def test_merged_pull_request_is_closed_and_notified(poller, source, notifier, store):
    source.authored = [make_pr()]
    poller.poll()
    source.authored, source.final = [], {"PR_1": "MERGED"}
    assert poller.poll().closed == 1
    assert notifier.titles() == ["🎉 acme/shop#1 merged"]
    assert store.open_pull_requests() == []


def test_pull_request_still_open_but_unmatched_is_dropped_quietly(poller, source, notifier, store):
    source.authored = [make_pr()]
    poller.poll()
    source.authored, source.final = [], {"PR_1": "OPEN"}
    poller.poll()
    assert notifier.sent == []
    assert store.open_pull_requests() == []


def test_team_review_request_names_the_team(poller, source, notifier, store):
    poller.poll()
    source.to_review = [make_pr(id="PR_R", role=Role.REVIEWER, author="bob", requested_teams=("qa",))]
    poller.poll()
    assert notifier.titles() == ["👀 bob asked qa for a review"]
    assert store.open_pull_requests()[0]["requested_teams"] == ["qa"]


def test_new_review_request_notifies_after_first_poll(poller, source, notifier, store):
    poller.poll()
    source.to_review = [make_pr(id="PR_R", role=Role.REVIEWER, author="bob", number=9)]
    poller.poll()
    assert notifier.titles() == ["👀 bob asked you for a review"]
    source.to_review = []
    poller.poll()
    assert len(notifier.sent) == 1
    assert store.open_pull_requests() == []


def test_review_queue_checks_never_notify(poller, source, notifier):
    source.to_review = [make_pr(id="PR_R", role=Role.REVIEWER, checks=RUNNING)]
    poller.poll()
    source.to_review = [make_pr(id="PR_R", role=Role.REVIEWER, checks=FAILED)]
    poller.poll()
    assert notifier.sent == []


def test_date_snooze_mutes_until_it_expires(poller, source, notifier, store, clock):
    source.authored = [make_pr(checks=RUNNING)]
    poller.poll()
    store.snooze("PR_1", to_iso(clock.now.replace(day=18)), to_iso(clock.now))
    source.authored = [make_pr(checks=FAILED)]
    poller.poll()
    assert notifier.sent == []
    clock.advance(days=2)
    source.authored = [make_pr(checks=PASSED)]
    poller.poll()
    assert notifier.titles() == ["✅ acme/shop#1: all checks passed"]
    assert store.snooze_for("PR_1") is None


def test_snooze_until_change_lifts_on_change(poller, source, notifier, store, clock):
    source.authored = [make_pr(checks=RUNNING)]
    poller.poll()
    store.snooze("PR_1", None, to_iso(clock.now))
    poller.poll()
    assert store.snooze_for("PR_1") is not None
    source.authored = [make_pr(checks=FAILED)]
    poller.poll()
    assert store.snooze_for("PR_1") is None
    assert notifier.titles() == ["❌ acme/shop#1: ci/runbot failing"]


def test_behind_by_is_stored(poller, source, store):
    source.authored = [make_pr()]
    source.behind = {"PR_1": 4}
    poller.poll()
    assert store.open_pull_requests()[0]["behind_by"] == 4


def test_github_failure_is_recorded(poller, source, store):
    source.error = "Bad credentials"
    with pytest.raises(GitHubError):
        poller.poll()
    assert store.last_poll()["error"] == "Bad credentials"


@pytest.mark.parametrize(
    ("checks", "minutes", "expected"),
    [
        (PASSED, 10, False),
        (PASSED, 30, True),
        (RUNNING, 5, True),
    ],
)
def test_due_polls_fast_only_while_checks_run(poller, source, clock, checks, minutes, expected):
    assert poller.due() == (True, "no recent successful poll")
    source.authored = [make_pr(checks=checks)]
    poller.poll()
    clock.advance(minutes=minutes)
    assert poller.due()[0] is expected


def test_due_retries_after_failure(poller, source):
    source.authored = [make_pr()]
    poller.poll()
    source.error = "network down"
    with pytest.raises(GitHubError):
        poller.poll()
    assert poller.due() == (True, "no recent successful poll")


def test_role_change_keeps_single_row(poller, source, store):
    pr = make_pr()
    source.authored = [pr]
    poller.poll()
    source.authored = [replace(pr, title="Renamed")]
    poller.poll()
    [row] = store.open_pull_requests()
    assert row["title"] == "Renamed"
