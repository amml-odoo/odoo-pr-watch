from dataclasses import dataclass
from enum import StrEnum


class CheckState(StrEnum):
    PENDING = "pending"
    SUCCESS = "success"
    FAILURE = "failure"
    ERROR = "error"
    CANCELLED = "cancelled"
    NEUTRAL = "neutral"
    SKIPPED = "skipped"

    @property
    def failed(self) -> bool:
        return self in {CheckState.FAILURE, CheckState.ERROR, CheckState.CANCELLED}

    @property
    def final(self) -> bool:
        return self is not CheckState.PENDING


class ReviewerState(StrEnum):
    REQUESTED = "requested"
    APPROVED = "approved"
    CHANGES = "changes"


class Role(StrEnum):
    AUTHOR = "author"
    REVIEWER = "reviewer"


class Action(StrEnum):
    CONFLICT = "conflict"
    FAILING = "failing"
    CHANGES = "changes"
    MERGE = "merge"
    ASSIGN = "assign"
    TO_REVIEW = "to_review"
    RUNNING = "running"
    DRAFT = "draft"
    WAITING = "waiting"


@dataclass(frozen=True)
class Group:
    action: Action
    title: str
    needs_you: bool


GROUPS: tuple[Group, ...] = (
    Group(Action.CONFLICT, "Resolve merge conflicts", True),
    Group(Action.FAILING, "Fix failing checks", True),
    Group(Action.CHANGES, "Address requested changes", True),
    Group(Action.MERGE, "Ready to merge", True),
    Group(Action.ASSIGN, "Assign a reviewer", True),
    Group(Action.TO_REVIEW, "Review requested from you", True),
    Group(Action.RUNNING, "Checks running", False),
    Group(Action.DRAFT, "Drafts", False),
    Group(Action.WAITING, "Waiting for review", False),
)
GROUP_TITLES = {group.action: group.title for group in GROUPS}


@dataclass(frozen=True)
class Check:
    name: str
    state: CheckState
    url: str | None = None


@dataclass(frozen=True)
class Reviewer:
    login: str
    state: ReviewerState
    requested_at: str | None = None
    is_team: bool = False


@dataclass(frozen=True)
class Task:
    id: str
    commits: tuple[str, ...] = ()


@dataclass(frozen=True)
class PullRequest:
    id: str
    role: Role
    repo: str
    number: int
    title: str
    url: str
    author: str = ""
    is_draft: bool = False
    mergeable: str = "MERGEABLE"
    merge_state: str = "UNKNOWN"
    review_decision: str | None = None
    base_ref: str = ""
    head_ref: str = ""
    head_sha: str = ""
    is_cross_repo: bool = False
    created_at: str = ""
    updated_at: str = ""
    checks: tuple[Check, ...] = ()
    reviewers: tuple[Reviewer, ...] = ()
    unresolved_threads: int = 0
    unresolved_url: str | None = None
    requested_me_at: str | None = None
    requested_teams: tuple[str, ...] = ()
    behind_by: int | None = None
    tasks: tuple[Task, ...] = ()

    @property
    def label(self) -> str:
        return f"{self.repo}#{self.number}"

    @property
    def failing_checks(self) -> tuple[Check, ...]:
        return tuple(check for check in self.checks if check.state.failed)

    @property
    def pending_checks(self) -> tuple[Check, ...]:
        return tuple(check for check in self.checks if check.state is CheckState.PENDING)
