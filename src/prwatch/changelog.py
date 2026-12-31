import re
from functools import cache
from importlib import resources
from pathlib import Path
from typing import Any

RELEASE_HEAD = re.compile(r"^## (\d+(?:\.\d+)*)(?: - (\S+))?\s*$")
GROUP_HEAD = re.compile(r"^### (.+?)\s*$")


def version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def parse(text: str) -> list[dict[str, Any]]:
    releases: list[dict[str, Any]] = []
    release = group = None
    for line in text.splitlines():
        if line.startswith("## "):
            match = RELEASE_HEAD.match(line)
            release = {"version": match[1], "date": match[2], "groups": []} if match else None
            if release:
                releases.append(release)
            group = None
        elif release is not None and (match := GROUP_HEAD.match(line)):
            group = {"title": match[1], "items": []}
            release["groups"].append(group)
        elif group is not None and line.startswith("- "):
            group["items"].append(line[2:].strip())
        elif group is not None and group["items"] and line.startswith("  ") and line.strip():
            group["items"][-1] += " " + line.strip()
    return releases


def between(releases: list[dict[str, Any]], after: str, upto: str) -> list[dict[str, Any]]:
    low, high = version_key(after), version_key(upto)
    return [release for release in releases if low < version_key(release["version"]) <= high]


def previous(releases: list[dict[str, Any]], current: str) -> str:
    older = [release["version"] for release in releases if version_key(release["version"]) < version_key(current)]
    return max(older, key=version_key, default="0")


@cache
def load() -> list[dict[str, Any]]:
    packaged = resources.files("prwatch").joinpath("CHANGELOG.md")
    if packaged.is_file():
        return parse(packaged.read_text(encoding="utf-8"))
    source = Path(__file__).resolve().parents[2] / "CHANGELOG.md"
    return parse(source.read_text(encoding="utf-8")) if source.is_file() else []
