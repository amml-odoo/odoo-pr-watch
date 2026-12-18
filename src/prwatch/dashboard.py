from datetime import datetime
from typing import Any

from prwatch.clock import from_iso
from prwatch.config import Config
from prwatch.models import GROUPS
from prwatch.store import Store


def dashboard(store: Store, config: Config, now: datetime) -> dict[str, Any]:
    prs = store.open_pull_requests()
    for pr in prs:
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
        "settings": {"stale_review_days": config.stale_review_days, "review_queue": bool(config.review_query)},
    }
