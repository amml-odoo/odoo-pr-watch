import hashlib
import json
import re
from collections.abc import Iterable

from prwatch.models import Action, PullRequest, ReviewerState, Role, Task

COMMIT_TASK = re.compile(r"\[(\d{6,9})\]")
TAG_PREFIX = re.compile(r"^(?:\[[^\]]*\]\s*)+")


def classify(pr: PullRequest) -> Action:
    if pr.role is Role.REVIEWER:
        return Action.TO_REVIEW
    if pr.mergeable == "CONFLICTING":
        return Action.CONFLICT
    if pr.failing_checks:
        return Action.FAILING
    states = {reviewer.state for reviewer in pr.reviewers}
    if pr.review_decision == "CHANGES_REQUESTED" or ReviewerState.CHANGES in states:
        return Action.CHANGES
    if pr.pending_checks:
        return Action.RUNNING
    if pr.is_draft:
        return Action.DRAFT
    if pr.review_decision == "APPROVED" or (pr.review_decision is None and ReviewerState.APPROVED in states):
        return Action.MERGE
    if not pr.reviewers:
        return Action.ASSIGN
    return Action.WAITING


def extract_tasks(messages: Iterable[str]) -> tuple[Task, ...]:
    commits: dict[str, list[str]] = {}
    for message in reversed(list(messages)):
        headline = message.partition("\n")[0].strip()
        summary = TAG_PREFIX.sub("", headline) or headline
        for task_id in dict.fromkeys(COMMIT_TASK.findall(headline)):
            commits.setdefault(task_id, []).append(summary)
    return tuple(Task(task_id, tuple(dict.fromkeys(reversed(summaries)))) for task_id, summaries in commits.items())


def fingerprint(pr: PullRequest, action: Action) -> str:
    payload = [
        action,
        pr.head_sha,
        pr.mergeable,
        pr.unresolved_threads,
        sorted((check.name, check.state) for check in pr.checks),
        sorted((reviewer.login, reviewer.state) for reviewer in pr.reviewers),
    ]
    return hashlib.sha256(json.dumps(payload).encode()).hexdigest()[:16]
