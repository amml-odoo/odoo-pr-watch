from datetime import datetime
from typing import Any

from prwatch.clock import from_iso, to_iso
from prwatch.config import Config
from prwatch.models import GROUPS, Action, since_review_url
from prwatch.poller import backoff_until
from prwatch.store import Store


def _active_backoff(store: Store, now: datetime) -> str | None:
    until = backoff_until(store)
    return to_iso(until) if until and now < until else None


def dashboard(store: Store, config: Config, now: datetime) -> dict[str, Any]:
    prs = [pr for pr in store.open_pull_requests() if pr["action"] != Action.REVIEWED]
    for pr in prs:
        pr["since_review_url"] = since_review_url(pr["url"], pr.pop("review_sha"), pr.pop("head_sha"))
        pr["back_commits"] = bool(pr["back_commits"])
        snooze = pr["snooze"]
        if snooze and snooze["until"] and from_iso(snooze["until"]) <= now:
            pr["snooze"] = None
        tasks = pr["tasks"] if config.task_url else []
        pr["tasks"] = [task | {"url": config.task_url.format(task_id=task["id"])} for task in tasks]
    return {
        "groups": [{"key": group.action, "title": group.title, "needs_you": group.needs_you} for group in GROUPS],
        "prs": prs,
        "last_poll": store.last_poll(),
        "last_ok": store.last_successful_poll_at(),
        "backoff_until": _active_backoff(store, now),
        "settings": {
            "stale_review_days": config.stale_review_days,
            "stale_pr_days": config.stale_pr_days,
            "review_queue": bool(config.review_query or config.reviewed_query),
            "theme": config.theme,
            "layout": config.layout,
            "review_order": config.review_order,
        },
    }
