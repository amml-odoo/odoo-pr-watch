from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from prwatch.github import GitHubError
from prwatch.models import Check, CheckState, PullRequest, Reviewer, ReviewerState, Role, Task
from prwatch.notifier import Notification

START = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)


def make_pr(**overrides: Any) -> PullRequest:
    defaults: dict[str, Any] = {
        "id": "PR_1",
        "role": Role.AUTHOR,
        "repo": "acme/shop",
        "number": 1,
        "title": "[ADD][1234567] shop_discount: volume discounts",
        "url": "https://github.com/acme/shop/pull/1",
        "author": "me",
        "head_sha": "a" * 40,
        "head_ref": "19.0-1234567-volume-discounts-abc",
        "tasks": (Task("1234567", ("shop_discount: volume discounts",)),),
        "base_ref": "19.0",
        "checks": (Check("ci/runbot", CheckState.SUCCESS, "https://runbot/1"),),
        "reviewers": (Reviewer("alice", ReviewerState.REQUESTED, "2026-12-15T09:00:00Z"),),
    }
    return PullRequest(**(defaults | overrides))


def check(name: str, state: CheckState, url: str | None = None) -> Check:
    return Check(name, state, url or f"https://runbot/{name}")


@dataclass
class Clock:
    now: datetime = START

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta: float) -> None:
        self.now += timedelta(**delta)


@dataclass
class FakeSource:
    authored: list[PullRequest] = field(default_factory=list)
    assigned: list[PullRequest] = field(default_factory=list)
    to_review: list[PullRequest] = field(default_factory=list)
    reviewed: list[PullRequest] = field(default_factory=list)
    final: dict[str, str] = field(default_factory=dict)
    behind: dict[str, int] = field(default_factory=dict)
    error: str | None = None
    comments: list[tuple[str, str]] = field(default_factory=list)
    markers: list[tuple[str, int, str, tuple[str, ...]]] = field(default_factory=list)
    compared: list[list[tuple[str, str]]] = field(default_factory=list)

    def pull_requests(self, query: str, role: Role) -> list[PullRequest]:
        if self.error:
            raise GitHubError(self.error)
        if role is Role.REVIEWER:
            return list(self.to_review)
        if role is Role.REVIEWED:
            return list(self.reviewed)
        return list(self.assigned if "assignee:" in query else self.authored)

    def final_states(self, ids: Sequence[str]) -> dict[str, str]:
        return {pr_id: self.final.get(pr_id, "CLOSED") for pr_id in ids}

    def behind_by(self, prs: Sequence[PullRequest]) -> dict[str, int]:
        self.compared.append([(pr.id, pr.head_ref) for pr in prs])
        return {pr.id: self.behind[pr.id] for pr in prs if pr.id in self.behind}

    def set_ignore_marker(self, repo: str, number: int, sha: str, checks) -> None:
        if self.error:
            raise GitHubError(self.error)
        self.markers.append((repo, number, sha, tuple(checks)))

    def add_comment(self, pr_id: str, body: str) -> str:
        if self.error:
            raise GitHubError(self.error)
        self.comments.append((pr_id, body))
        return f"https://github.com/acme/shop/pull/1#comment-{len(self.comments)}"


@dataclass
class RecordingNotifier:
    sent: list[Notification] = field(default_factory=list)

    def send(self, notification: Notification) -> None:
        self.sent.append(notification)

    def titles(self) -> list[str]:
        return [notification.title for notification in self.sent]


def search_node(**overrides: Any) -> dict[str, Any]:
    node: dict[str, Any] = {
        "id": "PR_node",
        "number": 7,
        "title": "19.0 7654321 stock report amml",
        "url": "https://github.com/acme/shop/pull/7",
        "isDraft": False,
        "isCrossRepository": False,
        "mergeable": "MERGEABLE",
        "mergeStateStatus": "CLEAN",
        "reviewDecision": None,
        "createdAt": "2026-12-10T08:00:00Z",
        "updatedAt": "2026-12-16T08:00:00Z",
        "baseRefName": "19.0",
        "headRefName": "feature",
        "additions": 120,
        "deletions": 30,
        "changedFiles": 4,
        "author": {"login": "bob"},
        "repository": {"nameWithOwner": "acme/shop"},
        "latestOpinionatedReviews": {"nodes": []},
        "reviewRequests": {"nodes": []},
        "timelineItems": {"nodes": []},
        "reviewThreads": {"nodes": []},
        "comments": {"nodes": []},
        "reviews": {"nodes": []},
        "history": {"nodes": [{"commit": {"message": "[ADD][7654321] stock_report: new report\n\nWhy."}}]},
        "commits": {"nodes": [{"commit": {"oid": "b" * 40, "statusCheckRollup": {"contexts": {"nodes": []}}}}]},
    }
    return node | overrides
