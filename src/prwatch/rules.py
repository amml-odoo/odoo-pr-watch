import hashlib
import json
import re
from collections.abc import Iterable
from typing import Any

from prwatch.models import Action, CheckState, PullRequest, ReviewerState, Role, Task

COMMIT_TASK = re.compile(r"\[(\d{6,9})\]")
TAG_PREFIX = re.compile(r"^(?:\[[^\]]*\]\s*)+")


def classify(pr: PullRequest) -> Action:
    if pr.role is Role.REVIEWER:
        return Action.TO_REVIEW
    if pr.role is Role.REVIEWED:
        if pr.back_to_you:
            return Action.BACK
        return Action.SENT_CHANGES if pr.requested_changes else Action.REVIEWED
    if pr.mergeable == "CONFLICTING":
        return Action.CONFLICT
    if pr.failing_checks:
        return Action.FAILING
    states = {reviewer.state for reviewer in pr.reviewers}
    if pr.review_decision == "CHANGES_REQUESTED" or ReviewerState.CHANGES in states:
        return Action.CHANGES
    if pr.awaiting_reply:
        return Action.REPLY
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


CHANGE_KINDS = (
    "commits",
    "check_failed",
    "checks_passed",
    "conflict",
    "conflict_resolved",
    "changes_requested",
    "approved",
    "review_requested",
    "comment",
    "threads_resolved",
    "moved",
)
QUIET_KINDS = frozenset({"check_failed", "checks_passed", "review_requested"})
CHANGE_LOG_SIZE = 10


def snapshot(pr: PullRequest, action: Action) -> dict[str, Any]:
    back_reply = pr.back_to_you.reply if pr.back_to_you else None
    return {
        "action": str(action),
        "head_sha": pr.head_sha,
        "mergeable": pr.mergeable,
        "unresolved_threads": pr.unresolved_threads,
        "reply_at": pr.awaiting_reply.at if pr.awaiting_reply else None,
        "back_reply_at": back_reply.at if back_reply else None,
        "checks": {check.name: str(check.state) for check in pr.checks},
        "failing": sorted(check.name for check in pr.failing_checks),
        "reviewers": {reviewer.login: str(reviewer.state) for reviewer in pr.reviewers},
    }


def _passed(state: dict[str, Any]) -> bool:
    checks = state["checks"]
    return bool(checks) and not state["failing"] and CheckState.PENDING not in checks.values()


def describe_changes(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    kinds = set()
    commits = before["head_sha"] != after["head_sha"]
    if commits:
        kinds.add("commits")
    if set(after["failing"]) - (set() if commits else set(before["failing"])):
        kinds.add("check_failed")
    if _passed(after) and (commits or not _passed(before)):
        kinds.add("checks_passed")
    if (after["mergeable"] == "CONFLICTING") != (before["mergeable"] == "CONFLICTING"):
        kinds.add("conflict" if after["mergeable"] == "CONFLICTING" else "conflict_resolved")
    for login, state in after["reviewers"].items():
        if state == before["reviewers"].get(login):
            continue
        kinds.add(
            {ReviewerState.APPROVED: "approved", ReviewerState.CHANGES: "changes_requested"}.get(
                state, "review_requested"
            )
        )
    new_reply = any(after[key] and after[key] != before[key] for key in ("reply_at", "back_reply_at"))
    if new_reply or after["unresolved_threads"] > before["unresolved_threads"]:
        kinds.add("comment")
    if after["unresolved_threads"] < before["unresolved_threads"]:
        kinds.add("threads_resolved")
    if not kinds and before["action"] != after["action"]:
        kinds.add("moved")
    return [kind for kind in CHANGE_KINDS if kind in kinds and kind not in QUIET_KINDS]


def fingerprint(pr: PullRequest, action: Action) -> str:
    payload = [
        action,
        pr.head_sha,
        pr.mergeable,
        pr.unresolved_threads,
        pr.awaiting_reply.at if pr.awaiting_reply else None,
        pr.back_to_you.reply.at if pr.back_to_you and pr.back_to_you.reply else None,
        sorted((check.name, check.state) for check in pr.checks),
        sorted((reviewer.login, reviewer.state) for reviewer in pr.reviewers),
    ]
    return hashlib.sha256(json.dumps(payload).encode()).hexdigest()[:16]
