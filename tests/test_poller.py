import threading
from dataclasses import replace

import pytest
from factories import START, FakeSource, check, make_pr

from prwatch.clock import to_iso
from prwatch.github import GitHubError
from prwatch.models import BackToYou, CheckState, MyReview, MyThreads, Reply, Reviewer, ReviewerState, Role
from prwatch.poller import NudgeError, Poller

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


def test_new_comment_notifies_once(poller, source, notifier, store):
    reply = Reply("alice", "2026-12-17T10:00:00Z", "https://c/1")
    source.authored = [make_pr()]
    poller.poll()
    source.authored = [make_pr(awaiting_reply=reply)]
    poller.poll()
    poller.poll()
    assert notifier.titles() == ["💬 alice is waiting for your reply"]
    assert notifier.sent[0].actions[0].url == "https://c/1"
    [row] = store.open_pull_requests()
    assert (row["action"], row["reply_from"], row["reply_url"]) == ("reply", "alice", "https://c/1")


def test_nudge_posts_comment_and_records_it(poller, source, store):
    source.authored = [make_pr()]
    poller.poll()
    url = poller.nudge("PR_1", "alice", "@alice gentle nudge")
    assert source.comments == [("PR_1", "@alice gentle nudge")]
    assert url.endswith("#comment-1")
    assert store.open_pull_requests()[0]["nudges"] == {"alice": to_iso(START)}


@pytest.mark.parametrize(
    ("pr", "login", "message"),
    [
        (make_pr(), "bob", "bob has no pending review"),
        (make_pr(reviewers=(Reviewer("qa", ReviewerState.REQUESTED, is_team=True),)), "qa", "qa has no pending review"),
        (make_pr(reviewers=(Reviewer("alice", ReviewerState.APPROVED),)), "alice", "alice has no pending review"),
        (make_pr(role=Role.REVIEWER), "alice", "No open pull request of yours"),
    ],
)
def test_nudge_only_pending_people_on_my_pull_requests(poller, source, pr, login, message):
    if pr.role is Role.REVIEWER:
        source.to_review = [pr]
    else:
        source.authored = [pr]
    poller.poll()
    with pytest.raises(NudgeError, match=message):
        poller.nudge(pr.id, login, "ping")
    assert source.comments == []


def test_changed_at_moves_only_when_something_relevant_changes(poller, source, store, clock):
    source.authored = [make_pr(checks=RUNNING)]
    poller.poll()
    assert store.open_pull_requests()[0]["changed_at"] == to_iso(START)
    clock.advance(minutes=30)
    source.authored = [make_pr(checks=RUNNING, title="Renamed")]
    poller.poll()
    assert store.open_pull_requests()[0]["changed_at"] == to_iso(START)
    clock.advance(minutes=30)
    source.authored = [make_pr(checks=PASSED)]
    poller.poll()
    assert store.open_pull_requests()[0]["changed_at"] == to_iso(START)
    clock.advance(minutes=30)
    source.authored = [make_pr(checks=PASSED, head_sha="c" * 40)]
    poller.poll()
    assert store.open_pull_requests()[0]["changed_at"] == to_iso(clock.now)


def test_all_four_searches_run_at_the_same_time(config, store, notifier, clock):
    class SlowSource(FakeSource):
        def __init__(self):
            super().__init__(authored=[make_pr()])
            self.barrier = threading.Barrier(4, timeout=2)

        def pull_requests(self, query, role):
            self.barrier.wait()
            return super().pull_requests(query, role)

    assert Poller(config, store, SlowSource(), notifier, clock).poll().open == 1


def test_behind_check_reuses_saved_branches_and_follows_up_on_changes(poller, source, store):
    source.authored = [make_pr()]
    source.behind = {"PR_1": 2}
    poller.poll()
    assert source.compared == [[("PR_1", "19.0-1234567-volume-discounts-abc")]]

    source.compared.clear()
    poller.poll()
    assert source.compared == [[("PR_1", "19.0-1234567-volume-discounts-abc")]]

    source.compared.clear()
    source.authored = [make_pr(head_ref="19.0-1234567-renamed-abc")]
    poller.poll()
    assert source.compared == [
        [("PR_1", "19.0-1234567-volume-discounts-abc")],
        [("PR_1", "19.0-1234567-renamed-abc")],
    ]
    assert store.open_pull_requests()[0]["behind_by"] == 2


def test_cross_repo_pull_requests_get_no_behind_count(poller, source, store):
    source.authored = [make_pr(is_cross_repo=True)]
    source.behind = {"PR_1": 5}
    poller.poll()
    poller.poll()
    assert store.open_pull_requests()[0]["behind_by"] is None


def reviewed_pr(**overrides):
    defaults = {"id": "PR_9", "number": 9, "role": Role.REVIEWED, "author": "bob"}
    return make_pr(**(defaults | {"my_review": MyReview("a" * 40, "2026-12-16T09:00:00Z")} | overrides))


def test_reviewed_pull_request_notifies_when_it_comes_back(poller, source, notifier, store):
    source.authored = [make_pr()]
    poller.poll()
    source.reviewed = [reviewed_pr()]
    poller.poll()
    assert notifier.titles() == []
    assert store.open_pull_requests()[-1]["action"] == "reviewed"

    pushed = reviewed_pr(head_sha="b" * 40, back_to_you=BackToYou(True))
    source.reviewed = [pushed]
    poller.poll()
    poller.poll()
    assert notifier.titles() == ["🔁 bob pushed new commits since your review"]
    assert notifier.sent[0].actions[0].url == f"https://github.com/acme/shop/pull/1/files/{'a' * 40}..{'b' * 40}"

    reply = Reply("bob", "2026-12-17T10:00:00Z", "https://c/bob")
    source.reviewed = [replace(pushed, back_to_you=BackToYou(True, reply))]
    poller.poll()
    assert notifier.titles()[-1] == "🔁 bob pushed and replied since your review"


def test_review_requested_again_notifies(poller, source, notifier):
    source.authored = [make_pr()]
    poller.poll()
    source.reviewed = [reviewed_pr()]
    poller.poll()
    source.reviewed = []
    source.to_review = [reviewed_pr(role=Role.REVIEWER)]
    poller.poll()
    assert notifier.titles() == ["👀 bob asked you for a review"]


def test_reviewed_pull_request_leaving_the_search_is_dropped_quietly(poller, source, notifier, store):
    source.authored = [make_pr()]
    poller.poll()
    source.reviewed = [reviewed_pr()]
    poller.poll()
    source.reviewed = []
    source.final = {"PR_9": "MERGED"}
    poller.poll()
    assert notifier.titles() == []
    assert [pr["id"] for pr in store.open_pull_requests()] == ["PR_1"]


def test_failure_notifies_at_once_and_passes_wait_for_the_whole_run(poller, source, notifier, clock):
    runbot, security = "ci/runbot", "ci/security"
    source.authored = [make_pr(checks=(check(runbot, CheckState.PENDING), check(security, CheckState.PENDING)))]
    poller.poll()
    source.authored = [make_pr(checks=(check(runbot, CheckState.PENDING), check(security, CheckState.FAILURE)))]
    poller.poll()
    assert notifier.titles() == ["❌ acme/shop#1: ci/security failing (1 still running)"]
    assert notifier.sent[0].body.endswith("ci/runbot pending, ci/security failure")
    source.authored = [make_pr(checks=(check(runbot, CheckState.SUCCESS), check(security, CheckState.FAILURE)))]
    poller.poll()
    assert len(notifier.sent) == 1
    pushed = "c" * 40
    source.authored = [make_pr(head_sha=pushed, checks=(check(runbot, CheckState.PENDING),))]
    poller.poll()
    source.authored = [
        make_pr(head_sha=pushed, checks=(check(runbot, CheckState.PENDING), check(security, CheckState.SUCCESS)))
    ]
    poller.poll()
    assert len(notifier.sent) == 1
    source.authored = [
        make_pr(head_sha=pushed, checks=(check(runbot, CheckState.SUCCESS), check(security, CheckState.SUCCESS)))
    ]
    poller.poll()
    assert notifier.titles()[-1] == "✅ acme/shop#1: all checks passed"


def test_your_thread_summary_reaches_the_dashboard(poller, source, store):
    source.reviewed = [reviewed_pr(my_threads=MyThreads(4, 3, 1, "https://t/1"))]
    poller.poll()
    [pr] = [row for row in store.open_pull_requests() if row["id"] == "PR_9"]
    assert pr["my_threads"] == {"total": 4, "resolved": 3, "answered": 1, "open_url": "https://t/1"}
