import json
import re
from collections.abc import Sequence

from prwatch.models import IgnoreMarker

BLOCK = re.compile(r"\s*<!-- prwatch:ignored (\{.*?\}) -->.*?<!-- /prwatch:ignored -->\s*", re.DOTALL)


def parse_marker(body: str | None) -> IgnoreMarker | None:
    match = BLOCK.search(body or "")
    if not match:
        return None
    try:
        data = json.loads(match.group(1))
        return IgnoreMarker(str(data["sha"]), tuple(str(name) for name in data["checks"]), str(data.get("by") or ""))
    except (ValueError, KeyError, TypeError):
        return None


def render_marker(sha: str, checks: Sequence[str], by: str) -> str:
    data = json.dumps({"sha": sha, "checks": list(checks), "by": by}).replace("--", "-\\u002d")
    names = ", ".join(f"`{name}`" for name in checks)
    return (
        f"<!-- prwatch:ignored {data} -->\n"
        f"> [!NOTE]\n"
        f"> **PR Watch:** {by} ignored the failing {names} on {sha[:7]}. The next push removes this note.\n"
        f"<!-- /prwatch:ignored -->"
    )


def with_marker(body: str | None, sha: str, checks: Sequence[str], by: str) -> str:
    body = body or ""
    if not checks and not BLOCK.search(body):
        return body
    base = BLOCK.sub("\n\n", body).strip()
    if not checks:
        return base
    block = render_marker(sha, checks, by)
    return f"{base}\n\n{block}" if base else block
