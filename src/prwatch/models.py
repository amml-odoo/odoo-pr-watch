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
    REVIEWED = "reviewed"


class Action(StrEnum):
    CONFLICT = "conflict"
    FAILING = "failing"
    CHANGES = "changes"
    REPLY = "reply"
    MERGE = "merge"
    ASSIGN = "assign"
    TO_REVIEW = "to_review"
    BACK = "back"
    SENT_CHANGES = "sent_changes"
    REVIEWED = "reviewed"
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
    Group(Action.REPLY, "Reply to comments", True),
    Group(Action.MERGE, "Ready to merge", True),
    Group(Action.ASSIGN, "Assign a reviewer", True),
    Group(Action.TO_REVIEW, "Review requested from you", True),
    Group(Action.BACK, "Back to you", True),
    Group(Action.SENT_CHANGES, "Changes requested", False),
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
    ignored: bool = False
    by_author: bool = False


@dataclass(frozen=True)
class Reviewer:
    login: str
    state: ReviewerState
    requested_at: str | None = None
    is_team: bool = False


@dataclass(frozen=True)
class Reply:
    login: str
    at: str
    url: str


@dataclass(frozen=True)
class MyThreads:
    total: int
    resolved: int
    answered: int
    open_url: str | None = None


@dataclass(frozen=True)
class IgnoreMarker:
    sha: str
    checks: tuple[str, ...]
    by: str = ""


@dataclass(frozen=True)
class MyReview:
    sha: str
    at: str


@dataclass(frozen=True)
class BackToYou:
    commits: bool
    reply: Reply | None = None


def since_review_url(url: str, review_sha: str | None, head_sha: str | None) -> str | None:
    if not review_sha or not head_sha or review_sha == head_sha:
        return None
    return f"{url}/files/{review_sha}..{head_sha}"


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
    head_at: str = ""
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
    awaiting_reply: Reply | None = None
    additions: int = 0
    deletions: int = 0
    changed_files: int = 0
    my_review: MyReview | None = None
    back_to_you: BackToYou | None = None
    requested_changes: bool = False
    ignore_marker: IgnoreMarker | None = None
    my_threads: MyThreads | None = None

    @property
    def since_review_url(self) -> str | None:
        return since_review_url(self.url, self.my_review.sha if self.my_review else None, self.head_sha)

    @property
    def label(self) -> str:
        return f"{self.repo}#{self.number}"

    @property
    def failing_checks(self) -> tuple[Check, ...]:
        return tuple(check for check in self.checks if check.state.failed and not check.ignored)

    @property
    def pending_checks(self) -> tuple[Check, ...]:
        return tuple(check for check in self.checks if check.state is CheckState.PENDING)
