import fcntl
import logging
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from prwatch.clock import from_iso, to_iso, utcnow
from prwatch.config import Config
from prwatch.github import GitHubError, PullRequestSource
from prwatch.models import GROUP_TITLES, Check, PullRequest, Role
from prwatch.notifier import Notification, NotificationAction, Notifier
from prwatch.rules import classify, fingerprint
from prwatch.store import Store

log = logging.getLogger(__name__)
SCHEDULER_SLACK = timedelta(seconds=30)


@dataclass
class PollResult:
    open: int = 0
    finished: int = 0
    closed: int = 0


@dataclass
class _Run:
    now: datetime
    first_run: bool
    result: PollResult = field(default_factory=PollResult)
    outbox: list[Notification] = field(default_factory=list)

    @property
    def stamp(self) -> str:
        return to_iso(self.now)


@contextmanager
def exclusive_lock(path: Path) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


class Poller:
    def __init__(
        self,
        config: Config,
        store: Store,
        source: PullRequestSource,
        notifier: Notifier,
        clock: Callable[[], datetime] = utcnow,
    ):
        self.config = config
        self.store = store
        self.source = source
        self.notifier = notifier
        self.clock = clock

    def due(self) -> tuple[bool, str]:
        last = self.store.last_poll()
        if last is None or not last["ok"]:
            return True, "no recent successful poll"
        if self.store.has_running_checks():
            return True, "checks are running"
        elapsed = self.clock() - from_iso(last["ts"])
        idle = timedelta(minutes=self.config.idle_minutes)
        if elapsed >= idle - SCHEDULER_SLACK:
            return True, "idle interval reached"
        return False, f"nothing running, next full poll in {int((idle - elapsed).total_seconds() // 60)} min"

    def poll(self) -> PollResult:
        with exclusive_lock(self.config.db_path.with_suffix(".lock")):
            run = _Run(now=self.clock(), first_run=self.store.last_successful_poll_at() is None)
            try:
                prs = self._fetch()
            except GitHubError as exc:
                self.store.record_poll(run.stamp, ok=False, error=str(exc))
                raise
            known = self.store.known_prs()
            seen = {pr.id for pr in prs}
            missing = [row for pr_id, row in known.items() if row["open"] and pr_id not in seen]
            final_states = self._final_states(missing)
            with self.store.transaction():
                for pr in prs:
                    self._process(run, pr, known.get(pr.id))
                self._close_missing(run, missing, final_states)
                self.store.record_poll(run.stamp, ok=True, pr_count=len(prs))
            run.result.open = len(prs)
        for notification in run.outbox:
            self.notifier.send(notification)
        return run.result

    def _fetch(self) -> list[PullRequest]:
        queries = (
            (self.config.author_query, Role.AUTHOR),
            (self.config.assignee_query, Role.AUTHOR),
            (self.config.review_query, Role.REVIEWER),
        )
        prs: dict[str, PullRequest] = {}
        for query, role in queries:
            if query:
                for pr in self.source.pull_requests(query, role):
                    prs.setdefault(pr.id, pr)
        authored = [pr for pr in prs.values() if pr.role is Role.AUTHOR]
        try:
            behind = self.source.behind_by(authored)
        except GitHubError as exc:
            log.warning("Could not compare branches with their base: %s", exc)
            behind = {}
        return [replace(pr, behind_by=behind.get(pr.id)) for pr in prs.values()]

    def _final_states(self, missing: Sequence[Any]) -> dict[str, str] | None:
        authored = [row["id"] for row in missing if row["role"] == Role.AUTHOR]
        if not authored:
            return {}
        try:
            return self.source.final_states(authored)
        except GitHubError as exc:
            log.warning("Could not fetch the final state of %d pull requests: %s", len(authored), exc)
            return None

    def _process(self, run: _Run, pr: PullRequest, previous: Any) -> None:
        action = classify(pr)
        current = fingerprint(pr, action)
        old_states = self.store.check_states(pr.id, pr.head_sha)
        finished = [check for check in pr.checks if check.state.final and old_states.get(check.name) != check.state]
        muted = self._muted(run, pr, current)
        self.store.save_pull_request(pr, action, current, run.stamp)

        if previous is None:
            self.store.add_event(run.stamp, pr.id, "registered", f"Registered {pr.label}: {pr.title}")
            if pr.role is Role.REVIEWER and not run.first_run:
                run.outbox.append(review_requested(pr))
            return
        if not previous["open"]:
            self.store.add_event(run.stamp, pr.id, "registered", f"{pr.label} reopened")
            return
        if previous["head_sha"] != pr.head_sha:
            self.store.add_event(run.stamp, pr.id, "push", f"{pr.label}: new commit {pr.head_sha[:7]}")
        if previous["action"] != action:
            self.store.add_event(run.stamp, pr.id, "action", f"{pr.label} → {GROUP_TITLES[action]}")
        if not finished or pr.role is not Role.AUTHOR:
            return
        summary = ", ".join(f"{check.name} {check.state}" for check in finished)
        self.store.add_event(run.stamp, pr.id, "failure" if pr.failing_checks else "checks", f"{pr.label}: {summary}")
        run.result.finished += len(finished)
        if not muted:
            run.outbox.append(checks_finished(pr, finished))

    def _muted(self, run: _Run, pr: PullRequest, current_fingerprint: str) -> bool:
        snooze = self.store.snooze_for(pr.id)
        if snooze is None:
            return False
        if snooze["until"]:
            if from_iso(snooze["until"]) > run.now:
                return True
            self.store.unsnooze(pr.id)
            return False
        if snooze["fingerprint"] == current_fingerprint:
            return True
        self.store.unsnooze(pr.id)
        self.store.add_event(run.stamp, pr.id, "unsnoozed", f"{pr.label} changed and is back on the board")
        return False

    def _close_missing(self, run: _Run, missing: Sequence[Any], final_states: dict[str, str] | None) -> None:
        for row in missing:
            label = f"{row['repo']}#{row['number']}"
            if row["role"] == Role.REVIEWER:
                self.store.close_pull_request(row["id"], "dropped", run.stamp)
                self.store.add_event(run.stamp, row["id"], "dropped", f"{label} left your review queue")
                continue
            if final_states is None:
                continue
            state = final_states.get(row["id"], "CLOSED").lower()
            if state == "open":
                self.store.close_pull_request(row["id"], "untracked", run.stamp)
                self.store.add_event(run.stamp, row["id"], "untracked", f"{label} no longer matches the search")
                continue
            self.store.close_pull_request(row["id"], state, run.stamp)
            self.store.add_event(run.stamp, row["id"], state, f"{label} {state}")
            run.outbox.append(pull_request_closed(label, row["title"], row["url"], state))
            run.result.closed += 1


def checks_finished(pr: PullRequest, finished: Sequence[Check]) -> Notification:
    failing, running = pr.failing_checks, pr.pending_checks
    if failing:
        title = f"❌ {pr.label}: {', '.join(check.name for check in failing)} failing"
        urgency, icon = "critical", "dialog-error"
    elif running:
        title = f"⏳ {pr.label}: {len(finished)} finished, {len(running)} still running"
        urgency, icon = "normal", "dialog-information"
    else:
        title = f"✅ {pr.label}: all checks passed"
        urgency, icon = "normal", "emblem-ok-symbolic"
    build_url = next((check.url for check in failing if check.url), None)
    actions = [NotificationAction("default", "Open", build_url or pr.url)]
    if build_url:
        actions.append(NotificationAction("build", "Open build", build_url))
    actions.append(NotificationAction("pr", "Open pull request", pr.url))
    body = f"{pr.title}\n" + ", ".join(f"{check.name} {check.state}" for check in finished)
    return Notification(title, body, urgency, icon, tuple(actions))


def review_requested(pr: PullRequest) -> Notification:
    reviewer = ", ".join(pr.requested_teams) if pr.requested_teams else "you"
    return Notification(
        f"👀 {pr.author} asked {reviewer} for a review",
        f"{pr.label}: {pr.title}",
        actions=(NotificationAction("default", "Open", pr.url), NotificationAction("pr", "Review", pr.url)),
    )


def pull_request_closed(label: str, title: str, url: str, state: str) -> Notification:
    emoji = "🎉" if state == "merged" else "🚫"
    return Notification(
        f"{emoji} {label} {state}",
        title,
        icon="emblem-ok-symbolic" if state == "merged" else "dialog-information",
        actions=(NotificationAction("default", "Open", url),),
    )
