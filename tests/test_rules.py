import pytest
from factories import check, make_pr

from prwatch.models import Action, BackToYou, CheckState, Reply, Reviewer, ReviewerState, Role, Task
from prwatch.rules import classify, extract_tasks, fingerprint

APPROVED = (Reviewer("alice", ReviewerState.APPROVED),)
CHANGES = (Reviewer("alice", ReviewerState.CHANGES),)
REPLY = Reply("alice", "2026-12-17T10:00:00Z", "https://c/1")


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"role": Role.REVIEWER, "mergeable": "CONFLICTING"}, Action.TO_REVIEW),
        ({"mergeable": "CONFLICTING", "checks": (check("ci", CheckState.FAILURE),)}, Action.CONFLICT),
        ({"checks": (check("ci", CheckState.ERROR),), "reviewers": CHANGES}, Action.FAILING),
        ({"checks": (check("ci", CheckState.CANCELLED),)}, Action.FAILING),
        ({"reviewers": CHANGES, "checks": (check("ci", CheckState.PENDING),)}, Action.CHANGES),
        ({"review_decision": "CHANGES_REQUESTED"}, Action.CHANGES),
        ({"review_decision": "CHANGES_REQUESTED", "awaiting_reply": REPLY}, Action.CHANGES),
        ({"awaiting_reply": REPLY, "checks": (check("ci", CheckState.PENDING),)}, Action.REPLY),
        ({"awaiting_reply": REPLY, "checks": (check("ci", CheckState.FAILURE),)}, Action.FAILING),
        ({"checks": (check("ci", CheckState.PENDING),)}, Action.RUNNING),
        ({"is_draft": True}, Action.DRAFT),
        ({"is_draft": True, "reviewers": ()}, Action.DRAFT),
        ({"review_decision": "APPROVED"}, Action.MERGE),
        ({"reviewers": APPROVED}, Action.MERGE),
        ({"reviewers": APPROVED, "review_decision": "REVIEW_REQUIRED"}, Action.WAITING),
        ({"reviewers": ()}, Action.ASSIGN),
        ({"reviewers": (), "checks": ()}, Action.ASSIGN),
        ({}, Action.WAITING),
    ],
)
def test_classify(overrides, expected):
    assert classify(make_pr(**overrides)) is expected


@pytest.mark.parametrize(
    ("messages", "expected"),
    [
        (
            ["[ADD][6815122] psae_project_soa: statement\n\nBody [9999999]"],
            (Task("6815122", ("psae_project_soa: statement",)),),
        ),
        (["[6689666][UPG] psae_base: bump to 20.0"], (Task("6689666", ("psae_base: bump to 20.0",)),)),
        (
            ["[ADD][6726470] a: x", "[ADD][6726464] b: y", "[FIX][6726470] a: z", "[FIX][6726470] a: z"],
            (Task("6726470", ("a: x", "a: z")), Task("6726464", ("b: y",))),
        ),
        (["[UPG][6698788] Upgrade", "[IMP] psae_bookings: clean up"], (Task("6698788", ("Upgrade",)),)),
        (["[6698788]"], (Task("6698788", ("[6698788]",)),)),
        (["Bump version to 19.0.1.0.0", "Fix #123", "[IMP] 1234567 in text"], ()),
        ([], ()),
    ],
)
def test_extract_tasks_newest_task_first_commits_in_order(messages, expected):
    assert extract_tasks(messages) == expected


def test_fingerprint_tracks_decision_relevant_changes():
    pr = make_pr()
    base = fingerprint(pr, classify(pr))
    assert fingerprint(make_pr(title="Renamed"), Action.WAITING) == base
    assert fingerprint(make_pr(checks=(check("ci/runbot", CheckState.FAILURE),)), Action.WAITING) != base
    assert fingerprint(make_pr(head_sha="c" * 40), Action.WAITING) != base
    assert fingerprint(make_pr(reviewers=APPROVED), Action.WAITING) != base
    assert fingerprint(make_pr(unresolved_threads=2), Action.WAITING) != base


def test_reviewed_pull_requests_come_back_only_when_something_changed():
    assert classify(make_pr(role=Role.REVIEWED)) is Action.REVIEWED
    assert classify(make_pr(role=Role.REVIEWED, back_to_you=BackToYou(True))) is Action.BACK


def test_reviewed_pull_requests_with_your_requested_changes_wait_for_the_author():
    assert classify(make_pr(role=Role.REVIEWED, requested_changes=True)) is Action.SENT_CHANGES
    assert classify(make_pr(role=Role.REVIEWED, requested_changes=True, back_to_you=BackToYou(True))) is Action.BACK
