from datetime import timedelta
from typing import Any

from prwatch.clock import from_iso, utcnow

CHECKS_EXPECTED = timedelta(minutes=5)
RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[90m"
GROUP_COLORS = {
    "conflict": "\033[35m",
    "failing": "\033[31m",
    "changes": "\033[33m",
    "reply": "\033[35m",
    "merge": "\033[32m",
    "assign": "\033[33m",
    "to_review": "\033[34m",
    "sent_changes": DIM,
    "running": "\033[34m",
    "draft": DIM,
    "waiting": "\033[36m",
}
CHECK_MARKS = {
    "pending": "\033[34m…\033[0m",
    "failure": "\033[31m✗\033[0m",
    "error": "\033[31m✗\033[0m",
    "cancelled": "\033[31m⊘\033[0m",
}
REVIEWER_MARKS = {"approved": "✓", "changes": "✗", "requested": "●"}


def render_status(state: dict[str, Any]) -> str:
    if not state["last_poll"]:
        return "No poll yet: run `prwatch poll`."
    lines: list[str] = []
    visible = [pr for pr in state["prs"] if not pr["snooze"]]
    for group in state["groups"]:
        prs = [pr for pr in visible if pr["action"] == group["key"]]
        if not prs:
            continue
        lines.append(f"\n{BOLD}{GROUP_COLORS.get(group['key'], '')}{group['title']}{RESET} {DIM}({len(prs)}){RESET}")
        for pr in prs:
            lines.append(f"  {pr['title']}  {DIM}{pr['repo']}#{pr['number']}{RESET}")
            lines.append(f"    {_people(pr)}  {DIM}|{RESET}  {_checks(pr)}")
    snoozed = len(state["prs"]) - len(visible)
    if snoozed:
        lines.append(f"\n{DIM}{snoozed} snoozed{RESET}")
    last = state["last_poll"]
    footer = f"Last successful poll: {state['last_ok'] or 'never'}"
    if not last["ok"]:
        footer += f"  \033[31mlast poll failed: {last['error']}{RESET}"
    lines.append(f"\n{DIM}{footer}{RESET}")
    return "\n".join(lines)


def _people(pr: dict[str, Any]) -> str:
    if pr["role"] != "author":
        via = f" via {', '.join(pr['requested_teams'])}" if pr["requested_teams"] else ""
        return f"by {pr['author']}{via}"
    if not pr["reviewers"]:
        return f"{DIM}no reviewer{RESET}"
    return " ".join(f"{REVIEWER_MARKS[r['state']]} {r['login']}" for r in pr["reviewers"])


def _no_checks(pr: dict[str, Any]) -> str:
    if not pr.get("head_at"):
        return f"{DIM}no checks{RESET}"
    if utcnow() - from_iso(pr["head_at"]) < CHECKS_EXPECTED:
        return f"{DIM}waiting for checks{RESET}"
    return "\033[33m⚠ no checks reported\033[0m"


def _checks(pr: dict[str, Any]) -> str:
    if not pr["checks"]:
        return _no_checks(pr)
    attention = [check for check in pr["checks"] if check["state"] in CHECK_MARKS]
    if not attention:
        return "\033[32m✓ all passed\033[0m"
    return " ".join(
        f"{DIM}⊘ {check['name']} ignored{RESET}"
        if check.get("ignored")
        else f"{CHECK_MARKS[check['state']]} {check['name']}"
        for check in attention
    )
