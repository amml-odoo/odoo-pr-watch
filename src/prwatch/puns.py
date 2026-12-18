import json
import logging
import threading
import time
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

SOURCE_URL = "https://jokeapi.dev"
API_URL = (
    "https://v2.jokeapi.dev/joke/Programming?safe-mode&blacklistFlags=nsfw,religious,political,racist,sexist,explicit"
)
RETRY_SECONDS = 3600
FALLBACK = (
    ("Why do programmers prefer dark mode?", "Because light attracts bugs."),
    ("Why did the developer go broke?", "Because he used up all his cache."),
    ("How many programmers does it take to change a light bulb?", "None, that's a hardware problem."),
    ("Why do Java developers wear glasses?", "Because they don't C#."),
    ("What is a programmer's favourite hangout place?", "Foo Bar."),
    ("Why was the JavaScript developer sad?", "Because he didn't Node how to Express himself."),
    ("Why did the function stop calling?", "It had too many arguments."),
    ("Why don't Git commits ever get lonely?", "They always come with a message."),
    ("What did the merge conflict say to the developer?", "We need to talk about our differences."),
    ("Why did the pull request go to therapy?", "It had too many unresolved conversations."),
)


def _fetch() -> dict[str, Any]:
    request = urllib.request.Request(API_URL, headers={"User-Agent": "prwatch", "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.load(response)


def parse(payload: dict[str, Any]) -> dict[str, str] | None:
    if payload.get("error"):
        return None
    if payload.get("type") == "twopart" and payload.get("setup") and payload.get("delivery"):
        return {"setup": payload["setup"], "punchline": payload["delivery"]}
    if payload.get("type") == "single" and payload.get("joke"):
        return {"setup": payload["joke"], "punchline": ""}
    return None


def fallback(day: date) -> dict[str, str]:
    setup, punchline = FALLBACK[day.toordinal() % len(FALLBACK)]
    return {"setup": setup, "punchline": punchline}


@dataclass
class DailyPun:
    cache_path: Path
    fetch: Callable[[], dict[str, Any]] = _fetch
    today: Callable[[], date] = date.today
    clock: Callable[[], float] = time.monotonic
    _retry_at: float = field(default=0.0, init=False)
    _thread: threading.Thread | None = field(default=None, init=False, repr=False)

    def current(self) -> dict[str, str]:
        day = self.today()
        cached = self._read()
        if cached and cached.get("date") == day.isoformat():
            return cached["pun"] | {"source": SOURCE_URL}
        self._refresh_soon()
        return fallback(day) | {"source": ""}

    def _read(self) -> dict[str, Any] | None:
        try:
            return json.loads(self.cache_path.read_text())
        except (OSError, ValueError):
            return None

    def _refresh_soon(self) -> None:
        if self.clock() < self._retry_at or (self._thread and self._thread.is_alive()):
            return
        self._retry_at = self.clock() + RETRY_SECONDS
        self._thread = threading.Thread(target=self._refresh, name="prwatch-pun", daemon=True)
        self._thread.start()

    def _refresh(self) -> None:
        try:
            pun = parse(self.fetch())
        except (OSError, ValueError) as exc:
            log.info("Could not fetch today's pun: %s", exc)
            return
        if pun is None:
            return
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_path.write_text(json.dumps({"date": self.today().isoformat(), "pun": pun}))
        self._retry_at = 0.0
