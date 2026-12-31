import json
import subprocess

import pytest
from factories import search_node

from prwatch.github import GitHubClient, GitHubError, parse_check, parse_pull_request
from prwatch.models import BackToYou, CheckState, MyReview, MyThreads, Reply, Reviewer, ReviewerState, Role


@pytest.mark.parametrize(
    ("node", "expected"),
    [
        ({"__typename": "StatusContext", "context": "ci/runbot", "state": "PENDING", "targetUrl": "u"}, "pending"),
        ({"__typename": "StatusContext", "context": "ci/runbot", "state": "ERROR", "targetUrl": "u"}, "error"),
        ({"__typename": "StatusContext", "context": "ci/runbot", "state": "EXPECTED", "targetUrl": None}, "pending"),
        ({"__typename": "CheckRun", "name": "lint", "status": "IN_PROGRESS", "conclusion": None}, "pending"),
        ({"__typename": "CheckRun", "name": "lint", "status": "COMPLETED", "conclusion": "TIMED_OUT"}, "failure"),
        ({"__typename": "CheckRun", "name": "lint", "status": "COMPLETED", "conclusion": "SKIPPED"}, "skipped"),
        ({"__typename": "CheckRun", "name": "lint", "status": "COMPLETED", "conclusion": None}, "neutral"),
    ],
)
def test_parse_check_normalizes_states(node, expected):
    assert parse_check(node).state == CheckState(expected)


def test_parse_check_ignores_unknown_types():
    assert parse_check({"__typename": "Something"}) is None


def test_parse_pull_request_merges_reviews_and_requests():
    node = search_node(
        latestOpinionatedReviews={
            "nodes": [
                {"state": "APPROVED", "author": {"login": "alice"}},
                {"state": "CHANGES_REQUESTED", "author": {"login": "carol"}},
                {"state": "DISMISSED", "author": {"login": "dave"}},
            ]
        },
        reviewRequests={"nodes": [{"requestedReviewer": {"login": "carol"}}, {"requestedReviewer": {"slug": "qa"}}]},
        timelineItems={
            "nodes": [
                {"createdAt": "2026-12-01T00:00:00Z", "requestedReviewer": {"login": "carol"}},
                {"createdAt": "2026-12-10T00:00:00Z", "requestedReviewer": {"login": "carol"}},
                {"createdAt": "2026-12-11T00:00:00Z", "requestedReviewer": {"slug": "qa"}},
            ]
        },
    )
    pr = parse_pull_request(node, Role.AUTHOR, "me")
    assert pr.reviewers == (
        Reviewer("alice", ReviewerState.APPROVED),
        Reviewer("carol", ReviewerState.REQUESTED, "2026-12-10T00:00:00Z"),
        Reviewer("qa", ReviewerState.REQUESTED, "2026-12-11T00:00:00Z", is_team=True),
    )
    assert pr.requested_me_at is None
    assert pr.requested_teams == ()


def test_review_requested_through_team_records_team_and_time():
    node = search_node(
        reviewRequests={"nodes": [{"requestedReviewer": {"slug": "qa"}}, {"requestedReviewer": {"login": "carol"}}]},
        timelineItems={"nodes": [{"createdAt": "2026-12-11T00:00:00Z", "requestedReviewer": {"slug": "qa"}}]},
    )
    pr = parse_pull_request(node, Role.REVIEWER, "me")
    assert (pr.requested_teams, pr.requested_me_at) == (("qa",), "2026-12-11T00:00:00Z")


def test_personal_review_request_wins_over_team():
    node = search_node(
        reviewRequests={"nodes": [{"requestedReviewer": {"slug": "qa"}}, {"requestedReviewer": {"login": "me"}}]},
        timelineItems={"nodes": [{"createdAt": "2026-12-12T00:00:00Z", "requestedReviewer": {"login": "me"}}]},
    )
    pr = parse_pull_request(node, Role.REVIEWER, "me")
    assert (pr.requested_teams, pr.requested_me_at) == ((), "2026-12-12T00:00:00Z")


def test_parse_pull_request_reads_threads_checks_and_my_request():
    node = search_node(
        reviewThreads={
            "nodes": [
                {"isResolved": True, "comments": {"nodes": [{"url": "https://c/1"}]}, "latest": {"nodes": []}},
                {"isResolved": False, "comments": {"nodes": [{"url": "https://c/2"}]}, "latest": {"nodes": []}},
                {"isResolved": False, "comments": {"nodes": []}, "latest": {"nodes": []}},
            ]
        },
        timelineItems={"nodes": [{"createdAt": "2026-12-12T00:00:00Z", "requestedReviewer": {"login": "me"}}]},
        commits={
            "nodes": [
                {
                    "commit": {
                        "oid": "c" * 40,
                        "statusCheckRollup": {
                            "contexts": {
                                "nodes": [
                                    {
                                        "__typename": "StatusContext",
                                        "context": "ci/security",
                                        "state": "SUCCESS",
                                        "targetUrl": "u1",
                                    },
                                    {
                                        "__typename": "StatusContext",
                                        "context": "ci/psxrunbot",
                                        "state": "FAILURE",
                                        "targetUrl": "u2",
                                    },
                                ]
                            }
                        },
                    }
                }
            ]
        },
    )
    pr = parse_pull_request(node, Role.REVIEWER, "me")
    assert (pr.unresolved_threads, pr.unresolved_url) == (2, "https://c/2")
    assert [check.name for check in pr.checks] == ["ci/psxrunbot", "ci/security"]
    assert pr.requested_me_at == "2026-12-12T00:00:00Z"
    assert pr.author == "bob"
    assert pr.head_sha == "c" * 40
    assert [(task.id, task.commits) for task in pr.tasks] == [("7654321", ("stock_report: new report",))]


def test_parse_pull_request_without_commits_or_rollup():
    pr = parse_pull_request(search_node(commits={"nodes": []}, author=None), Role.AUTHOR, "me")
    assert (pr.head_sha, pr.checks, pr.author) == ("", (), "ghost")


def test_parse_pull_request_takes_tasks_from_commits_not_branch():
    history = {
        "nodes": [
            {"commit": {"message": "[6689666][UPG] psae_base: bump to 20.0"}},
            {"commit": {"message": "[ADD][6689670] psae_hide_product_costs: restrict cost fields"}},
            {"commit": {"message": "Merge branch '20.0' into feature"}},
        ]
    }
    node = search_node(headRefName="20.0-1111111-other-amml", title="[2222222] title", history=history)
    tasks = parse_pull_request(node, Role.AUTHOR, "me").tasks
    assert [task.id for task in tasks] == ["6689670", "6689666"]


@pytest.fixture
def gh(monkeypatch):
    calls = []

    def respond(stdout, returncode=0):
        def fake_run(command, **kwargs):
            calls.append(command)
            return subprocess.CompletedProcess(command, returncode, stdout=json.dumps(stdout), stderr="boom")

        monkeypatch.setattr(subprocess, "run", fake_run)
        return calls

    monkeypatch.setattr("prwatch.github.shutil.which", lambda name: f"/usr/bin/{name}")
    return respond


def test_graphql_raises_on_errors(gh):
    gh({"data": None, "errors": [{"message": "Bad credentials"}]}, returncode=1)
    with pytest.raises(GitHubError, match="Bad credentials"):
        GitHubClient().graphql("query { viewer { login } }")


def test_graphql_returns_partial_data_when_allowed(gh):
    gh({"data": {"pr0": None, "pr1": {"ref": None}}, "errors": [{"message": "Could not resolve"}]}, returncode=1)
    assert GitHubClient().graphql("query { x }", allow_partial=True) == {"pr0": None, "pr1": {"ref": None}}


def test_behind_by_batches_compare_queries(gh):
    from factories import make_pr

    calls = gh({"data": {"pr0": {"ref": {"compare": {"behindBy": 3}}}, "pr1": {"ref": None}}})
    prs = [make_pr(id="A"), make_pr(id="B", head_ref="other"), make_pr(id="C", is_cross_repo=True)]
    assert GitHubClient().behind_by(prs) == {"A": 3}
    assert len(calls) == 1
    assert '"refs/heads/19.0"' in calls[0][4]


def test_missing_gh_is_reported(monkeypatch):
    monkeypatch.setattr("prwatch.github.shutil.which", lambda name: None)
    with pytest.raises(GitHubError, match="not found"):
        GitHubClient().graphql("query { x }")


def comment(login, at, typename="User"):
    return {"author": {"__typename": typename, "login": login}, "createdAt": at, "url": f"https://c/{login}/{at}"}


def thread(resolved, *comments):
    return {"isResolved": resolved, "comments": {"nodes": []}, "latest": {"nodes": list(comments)}}


def review(login, state, at, body=""):
    author = {"__typename": "User", "login": login}
    return {"author": author, "state": state, "submittedAt": at, "bodyText": body, "url": f"https://r/{login}"}


def reply_node(**overrides):
    commit = {"commit": {"oid": "c" * 40, "committedDate": "2026-12-17T10:00:00Z", "statusCheckRollup": None}}
    return search_node(commits={"nodes": [commit]}, **overrides)


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({}, None),
        ({"comments": {"nodes": [comment("alice", "2026-12-17T09:00:00Z")]}}, None),
        ({"comments": {"nodes": [comment("alice", "2026-12-17T11:00:00Z")]}}, ("alice", "2026-12-17T11:00:00Z")),
        (
            {"comments": {"nodes": [comment("alice", "2026-12-17T11:00:00Z"), comment("me", "2026-12-17T12:00:00Z")]}},
            None,
        ),
        ({"comments": {"nodes": [comment("robodoo", "2026-12-17T11:00:00Z", "Bot")]}}, None),
        (
            {"reviewThreads": {"nodes": [thread(False, comment("bob", "2026-12-17T12:00:00Z"))]}},
            ("bob", "2026-12-17T12:00:00Z"),
        ),
        ({"reviewThreads": {"nodes": [thread(True, comment("bob", "2026-12-17T12:00:00Z"))]}}, None),
        (
            {"reviews": {"nodes": [review("carol", "COMMENTED", "2026-12-17T12:00:00Z", "Why this?")]}},
            ("carol", "2026-12-17T12:00:00Z"),
        ),
        ({"reviews": {"nodes": [review("carol", "COMMENTED", "2026-12-17T12:00:00Z")]}}, None),
        ({"reviews": {"nodes": [review("carol", "APPROVED", "2026-12-17T12:00:00Z", "LGTM")]}}, None),
    ],
)
def test_awaiting_reply_compares_others_with_my_last_activity(overrides, expected):
    pr = parse_pull_request(reply_node(**overrides), Role.AUTHOR, "me")
    assert ((pr.awaiting_reply.login, pr.awaiting_reply.at) if pr.awaiting_reply else None) == expected


def test_reviewer_role_never_awaits_reply():
    node = reply_node(comments={"nodes": [comment("alice", "2026-12-17T11:00:00Z")]})
    assert parse_pull_request(node, Role.REVIEWER, "me").awaiting_reply is None


def my_review(at, sha="a" * 40, state="CHANGES_REQUESTED"):
    return review("me", state, at, "Please fix") | {"commit": {"oid": sha}}


def test_parse_pull_request_reads_size():
    pr = parse_pull_request(search_node(), Role.REVIEWER, "me")
    assert (pr.additions, pr.deletions, pr.changed_files) == (120, 30, 4)


def test_my_last_review_is_the_latest_one_with_its_commit():
    node = reply_node(
        reviews={"nodes": [my_review("2026-12-15T09:00:00Z", "1" * 40), my_review("2026-12-16T09:00:00Z", "2" * 40)]}
    )
    pr = parse_pull_request(node, Role.REVIEWER, "me")
    assert pr.my_review == MyReview("2" * 40, "2026-12-16T09:00:00Z")
    assert pr.since_review_url == f"https://github.com/acme/shop/pull/7/files/{'2' * 40}..{'c' * 40}"
    assert pr.back_to_you is None
    assert parse_pull_request(node, Role.AUTHOR, "me").my_review is None


@pytest.mark.parametrize(
    ("sha", "extra", "expected"),
    [
        ("c" * 40, {}, None),
        ("a" * 40, {}, BackToYou(True)),
        ("c" * 40, {"comments": {"nodes": [comment("bob", "2026-12-15T08:00:00Z")]}}, None),
        ("c" * 40, {"comments": {"nodes": [comment("alice", "2026-12-17T08:00:00Z")]}}, None),
        (
            "c" * 40,
            {"comments": {"nodes": [comment("bob", "2026-12-17T08:00:00Z")]}},
            BackToYou(False, Reply("bob", "2026-12-17T08:00:00Z", "https://c/bob/2026-12-17T08:00:00Z")),
        ),
        (
            "a" * 40,
            {"reviewThreads": {"nodes": [thread(False, comment("bob", "2026-12-17T09:30:00Z"))]}},
            BackToYou(True, Reply("bob", "2026-12-17T09:30:00Z", "https://c/bob/2026-12-17T09:30:00Z")),
        ),
    ],
)
def test_back_to_you_after_new_commits_or_an_author_reply(sha, extra, expected):
    node = reply_node(reviews={"nodes": [my_review("2026-12-16T09:00:00Z", sha)]}, **extra)
    assert parse_pull_request(node, Role.REVIEWED, "me").back_to_you == expected


def test_back_to_you_needs_a_review_of_mine():
    node = reply_node(comments={"nodes": [comment("bob", "2026-12-17T08:00:00Z")]})
    assert parse_pull_request(node, Role.REVIEWED, "me").back_to_you is None


def test_reviewed_pull_request_knows_when_you_requested_changes():
    node = search_node(latestOpinionatedReviews={"nodes": [{"state": "CHANGES_REQUESTED", "author": {"login": "me"}}]})
    assert parse_pull_request(node, Role.REVIEWED, "me").requested_changes is True
    assert parse_pull_request(node, Role.REVIEWER, "me").requested_changes is False
    other = search_node(
        latestOpinionatedReviews={"nodes": [{"state": "CHANGES_REQUESTED", "author": {"login": "carol"}}]}
    )
    assert parse_pull_request(other, Role.REVIEWED, "me").requested_changes is False


def started(login, resolved, latest_by, url):
    return {
        "isResolved": resolved,
        "comments": {"nodes": [{"url": url, "author": {"login": login}}]},
        "latest": {"nodes": [{"author": {"__typename": "User", "login": latest_by}, "createdAt": "x", "url": url}]},
    }


def test_reviewer_sees_what_happened_to_their_threads():
    node = search_node(
        reviewThreads={
            "nodes": [
                started("me", True, "bob", "https://t/1"),
                started("me", False, "me", "https://t/2"),
                started("me", False, "bob", "https://t/3"),
                started("carol", False, "bob", "https://t/4"),
            ]
        }
    )
    assert parse_pull_request(node, Role.REVIEWED, "me").my_threads == MyThreads(3, 1, 1, "https://t/3")
    assert parse_pull_request(node, Role.AUTHOR, "me").my_threads is None
    assert parse_pull_request(search_node(), Role.REVIEWER, "me").my_threads is None


def test_unanswered_threads_link_to_the_first_open_one():
    node = search_node(reviewThreads={"nodes": [started("me", False, "me", "https://t/9")]})
    assert parse_pull_request(node, Role.REVIEWER, "me").my_threads == MyThreads(1, 0, 0, "https://t/9")
