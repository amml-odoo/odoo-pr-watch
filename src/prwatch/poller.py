import fcntl
import json
import logging
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from prwatch.clock import from_iso, to_iso, utcnow
from prwatch.config import Config
from prwatch.github import GitHubError, PullRequestSource, is_rate_limit
from prwatch.models import GROUP_TITLES, Action, BackToYou, Check, PullRequest, Reply, ReviewerState, Role
from prwatch.notifier import Notification, NotificationAction, Notifier
from prwatch.rules import CHANGE_LOG_SIZE, classify, describe_changes, fingerprint, snapshot
from prwatch.store import Store

log = logging.getLogger(__name__)
SCHEDULER_SLACK = timedelta(seconds=30)
FAILURE_ALERT_AFTER = 3
BACKOFF_FIRST = timedelta(minutes=2)
BACKOFF_MAX = timedelta(hours=1)
RETENTION = timedelta(days=90)
FIRST_CHECKS_WINDOW = timedelta(minutes=30)
STREAK_WINDOW = 50


class PollDeferred(GitHubError):
    pass


def failure_streak(store: Store, *, rate_limited_only: bool = False) -> list[dict[str, Any]]:
    streak = []
    for poll in store.recent_polls(STREAK_WINDOW):
        if poll["ok"] or (rate_limited_only and not is_rate_limit(poll["error"])):
            break
        streak.append(poll)
    return streak


def backoff_until(store: Store) -> datetime | None:
    streak = failure_streak(store, rate_limited_only=True)
    if not streak:
        return None
    return from_iso(streak[0]["ts"]) + min(BACKOFF_FIRST * 2 ** (len(streak) - 1), BACKOFF_MAX)


def _local_time(value: datetime) -> str:
    return value.astimezone().strftime("%H:%M")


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


class NudgeError(ValueError):
    pass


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
        until = backoff_until(self.store)
        if until and self.clock() < until:
            return False, f"GitHub rate limit, next try after {_local_time(until)}"
        last = self.store.last_poll()
        if last is None or not last["ok"]:
            return True, "no recent successful poll"
        if self.store.has_running_checks():
            return True, "checks are running"
        if self.store.awaiting_first_checks(to_iso(self.clock() - FIRST_CHECKS_WINDOW)):
            return True, "waiting for checks after a push"
        elapsed = self.clock() - from_iso(last["ts"])
        idle = timedelta(minutes=self.config.idle_minutes)
        if elapsed >= idle - SCHEDULER_SLACK:
            return True, "idle interval reached"
        return False, f"nothing running, next full poll in {int((idle - elapsed).total_seconds() // 60)} min"

    def poll(self) -> PollResult:
        with exclusive_lock(self.config.db_path.with_suffix(".lock")):
            run = _Run(now=self.clock(), first_run=self.store.last_successful_poll_at() is None)
            until = backoff_until(self.store)
            if until and run.now < until:
                raise PollDeferred(f"GitHub asked prwatch to slow down, next try after {_local_time(until)}")
            failed_before = len(failure_streak(self.store))
            known = self.store.known_prs()
            try:
                prs = self._fetch(known)
            except GitHubError as exc:
                self.store.record_poll(run.stamp, ok=False, error=str(exc))
                if failed_before + 1 == FAILURE_ALERT_AFTER:
                    self.notifier.send(polling_failing(FAILURE_ALERT_AFTER, exc))
                raise
            seen = {pr.id for pr in prs}
            missing = [row for pr_id, row in known.items() if row["open"] and pr_id not in seen]
            final_states = self._final_states(missing)
            with self.store.transaction():
                for pr in prs:
                    self._process(run, pr, known.get(pr.id))
                self._close_missing(run, missing, final_states)
                self.store.record_poll(run.stamp, ok=True, pr_count=len(prs))
                self.store.prune(to_iso(run.now - RETENTION))
            if failed_before >= FAILURE_ALERT_AFTER:
                run.outbox.append(polling_again(failed_before))
            run.result.open = len(prs)
        for notification in run.outbox:
            self.notifier.send(notification)
        return run.result

    def _fetch(self, known: dict[str, Any]) -> list[PullRequest]:
        searches = [
            (query, role)
            for query, role in (
                (self.config.author_query, Role.AUTHOR),
                (self.config.assignee_query, Role.AUTHOR),
                (self.config.review_query, Role.REVIEWER),
                (self.config.reviewed_query, Role.REVIEWED),
            )
            if query
        ]
        saved = [_saved_branch(row) for row in known.values() if row["open"] and row["role"] == Role.AUTHOR]
        with ThreadPoolExecutor(max_workers=len(searches) + 1, thread_name_prefix="prwatch-fetch") as pool:
            saved_behind = pool.submit(self._behind, saved)
            results = [pool.submit(self.source.pull_requests, query, role) for query, role in searches]
            prs: dict[str, PullRequest] = {}
            for result in results:
                for pr in result.result():
                    prs.setdefault(pr.id, pr)
            behind = saved_behind.result()
        authored = [pr for pr in prs.values() if pr.role is Role.AUTHOR and not pr.is_cross_repo]
        saved_refs = {pr.id: (pr.base_ref, pr.head_ref) for pr in saved}
        behind |= self._behind([pr for pr in authored if saved_refs.get(pr.id) != (pr.base_ref, pr.head_ref)])
        counted = {pr.id for pr in authored}
        return [replace(pr, behind_by=behind.get(pr.id) if pr.id in counted else None) for pr in prs.values()]

    def _behind(self, prs: Sequence[PullRequest]) -> dict[str, int]:
        if not prs:
            return {}
        try:
            return self.source.behind_by(prs)
        except GitHubError as exc:
            log.warning("Could not compare branches with their base: %s", exc)
            return {}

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
        pr = replace(pr, head_at=_pushed_at(pr, previous))
        self._drop_stale_marker(pr)
        pr = replace(pr, checks=_with_ignores(pr, self.store.ignored_checks(pr.id, pr.head_sha)))
        action = classify(pr)
        current = fingerprint(pr, action)
        old_states = self.store.check_states(pr.id, pr.head_sha)
        finished = [check for check in pr.checks if check.state.final and old_states.get(check.name) != check.state]
        muted = self._muted(run, pr, current)
        state = snapshot(pr, action)
        change_log, changed = _change_log(previous, current, state, run.stamp)
        self.store.save_pull_request(pr, action, current, run.stamp, state, change_log, changed)

        if previous is None:
            self.store.add_event(run.stamp, pr.id, "registered", f"Registered {pr.label}: {pr.title}")
            if pr.role is Role.REVIEWER and not run.first_run:
                run.outbox.append(review_requested(pr))
            return
        if pr.role is Role.REVIEWER and previous["role"] != Role.REVIEWER and previous["open"]:
            self.store.add_event(run.stamp, pr.id, "review", f"{pr.author} asked you to review {pr.label} again")
            if not muted:
                run.outbox.append(review_requested(pr))
        if not previous["open"]:
            self.store.add_event(run.stamp, pr.id, "registered", f"{pr.label} reopened")
            return
        if previous["head_sha"] != pr.head_sha:
            self.store.add_event(run.stamp, pr.id, "push", f"{pr.label}: new commit {pr.head_sha[:7]}")
        if previous["action"] != action:
            title = GROUP_TITLES.get(action, "Reviewed, waiting on the author")
            self.store.add_event(run.stamp, pr.id, "action", f"{pr.label} → {title}")
        back = pr.back_to_you
        if back and _back_changed(previous, pr):
            self.store.add_event(run.stamp, pr.id, "back", f"{pr.label} is back to you: {_back_reason(pr, back)}")
            if not muted:
                run.outbox.append(back_to_you(pr, back))
        reply = pr.awaiting_reply
        if reply and previous["reply_at"] != reply.at:
            self.store.add_event(run.stamp, pr.id, "comment", f"{reply.login} is waiting for a reply on {pr.label}")
            if not muted:
                run.outbox.append(comment_waiting(pr, reply))
        if not finished or pr.role is not Role.AUTHOR:
            return
        summary = ", ".join(f"{check.name} {check.state}" for check in finished)
        self.store.add_event(run.stamp, pr.id, "failure" if pr.failing_checks else "checks", f"{pr.label}: {summary}")
        run.result.finished += len(finished)
        new_failure = any(check.state.failed and not check.ignored for check in finished)
        run_done_clean = not pr.pending_checks and not pr.failing_checks
        if not muted and (new_failure or run_done_clean):
            run.outbox.append(checks_finished(pr))

    def nudge(self, pr_id: str, login: str, body: str) -> str:
        row = self.store.open_pull_request(pr_id)
        if row is None or row["role"] != Role.AUTHOR:
            raise NudgeError("No open pull request of yours with this id")
        reviewers = json.loads(row["reviewers"] or "[]")
        pending = {r["login"] for r in reviewers if r["state"] == ReviewerState.REQUESTED and not r["is_team"]}
        if login not in pending:
            raise NudgeError(f"{login} has no pending review on this pull request")
        url = self.source.add_comment(pr_id, body)
        stamp = to_iso(self.clock())
        with self.store.transaction():
            self.store.record_nudge(pr_id, login, stamp, url)
            self.store.add_event(stamp, pr_id, "nudge", f"Nudged {login} on {row['repo']}#{row['number']}")
        return url

    def share_ignores(self, pr_id: str, name: str, ignored: bool) -> None:
        found = self.store.shared_ignores(pr_id)
        if found is None or found[0]["role"] != Role.AUTHOR:
            return
        row, names = found
        names = names | {name} if ignored else names - {name}
        self.source.set_ignore_marker(row["repo"], row["number"], row["head_sha"], sorted(names))

    def _drop_stale_marker(self, pr: PullRequest) -> None:
        marker = pr.ignore_marker
        if pr.role is not Role.AUTHOR or marker is None or marker.sha == pr.head_sha:
            return
        try:
            self.source.set_ignore_marker(pr.repo, pr.number, pr.head_sha, ())
        except GitHubError as exc:
            log.warning("Could not remove the ignored-checks note from %s: %s", pr.label, exc)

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
            if row["role"] != Role.AUTHOR:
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


def polling_failing(count: int, error: GitHubError) -> Notification:
    if is_rate_limit(str(error)):
        hint = "GitHub is limiting requests. prwatch waits longer between tries and retries on its own."
    else:
        hint = "Check `gh auth status` in a terminal, then press Poll now on the dashboard."
    return Notification(
        "⚠️ prwatch can't poll GitHub",
        f"The last {count} polls failed, so your board is not updating.\n{hint}\n{error}",
        "critical",
        "dialog-warning",
    )


def polling_again(failed: int) -> Notification:
    return Notification("✅ prwatch is polling again", f"GitHub answered after {failed} failed polls.")


def checks_finished(pr: PullRequest) -> Notification:
    failing, running = pr.failing_checks, pr.pending_checks
    if failing:
        still = f" ({len(running)} still running)" if running else ""
        title = f"❌ {pr.label}: {', '.join(check.name for check in failing)} failing{still}"
        urgency, icon = "critical", "dialog-error"
    elif any(check.ignored and check.state.failed for check in pr.checks):
        title = f"✅ {pr.label}: checks passed, ignored failures aside"
        urgency, icon = "normal", "emblem-ok-symbolic"
    else:
        title = f"✅ {pr.label}: all checks passed"
        urgency, icon = "normal", "emblem-ok-symbolic"
    build_url = next((check.url for check in failing if check.url), None)
    actions = [NotificationAction("default", "Open", build_url or pr.url)]
    if build_url:
        actions.append(NotificationAction("build", "Open build", build_url))
    actions.append(NotificationAction("pr", "Open pull request", pr.url))
    body = f"{pr.title}\n" + ", ".join(f"{check.name} {check.state}" for check in pr.checks)
    return Notification(title, body, urgency, icon, tuple(actions))


def comment_waiting(pr: PullRequest, reply: Reply) -> Notification:
    return Notification(
        f"💬 {reply.login} is waiting for your reply",
        f"{pr.label}: {pr.title}",
        actions=(
            NotificationAction("default", "Open", reply.url),
            NotificationAction("pr", "Open pull request", pr.url),
        ),
    )


def _back_changed(previous: Any, pr: PullRequest) -> bool:
    back = pr.back_to_you
    if previous["action"] != Action.BACK:
        return True
    if back.commits and previous["head_sha"] != pr.head_sha:
        return True
    return bool(back.reply) and previous["back_reply_at"] != back.reply.at


def _back_reason(pr: PullRequest, back: BackToYou) -> str:
    if back.commits and back.reply:
        return f"{pr.author} pushed and replied since your review"
    if back.commits:
        return f"{pr.author} pushed new commits since your review"
    return f"{back.reply.login} replied since your review"


def back_to_you(pr: PullRequest, back: BackToYou) -> Notification:
    target = pr.since_review_url if back.commits else back.reply.url
    actions = [NotificationAction("default", "Open", target or pr.url)]
    if pr.since_review_url:
        actions.append(NotificationAction("changes", "View changes", pr.since_review_url))
    if back.reply:
        actions.append(NotificationAction("reply", "Open reply", back.reply.url))
    return Notification(f"🔁 {_back_reason(pr, back)}", f"{pr.label}: {pr.title}", actions=tuple(actions))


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


def _change_log(previous: Any, current: str, state: dict[str, Any], now: str) -> tuple[list[dict[str, Any]], bool]:
    if previous is None:
        return [], True
    log = json.loads(previous["change_log"])
    if previous["fingerprint"] == current:
        return log, False
    kinds = describe_changes(json.loads(previous["snapshot"]), state) if previous["snapshot"] else []
    if previous["snapshot"] and not kinds:
        return log, False
    return [*log, {"at": now, "kinds": kinds}][-CHANGE_LOG_SIZE:], True


def _with_ignores(pr: PullRequest, local: set[str]) -> tuple[Check, ...]:
    marker = pr.ignore_marker
    shared = set(marker.checks) if marker and marker.sha == pr.head_sha else set()
    if not local and not shared:
        return pr.checks
    return tuple(
        replace(
            check,
            ignored=check.name in local or (check.state.failed and check.name in shared),
            by_author=check.state.failed and check.name in shared,
        )
        for check in pr.checks
    )


def _pushed_at(pr: PullRequest, previous: Any) -> str:
    if previous is None:
        pushed = pr.head_at
    elif previous["head_sha"] == pr.head_sha:
        pushed = previous["head_at"] or pr.head_at
    else:
        pushed = max(pr.head_at, previous["last_seen"] or "")
    return max(pushed, pr.created_at) if pushed else pushed


def _saved_branch(row: Any) -> PullRequest:
    return PullRequest(
        id=row["id"],
        role=Role.AUTHOR,
        repo=row["repo"],
        number=row["number"],
        title=row["title"],
        url=row["url"],
        base_ref=row["base_ref"] or "",
        head_ref=row["head_ref"] or "",
    )
