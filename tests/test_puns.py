import json
from datetime import date

import pytest

from prwatch.puns import FALLBACK, SOURCE_URL, DailyPun, fallback, parse

TWO_PART = {"error": False, "type": "twopart", "setup": "Why do programmers prefer dark mode?", "delivery": "Bugs."}


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (TWO_PART, {"setup": "Why do programmers prefer dark mode?", "punchline": "Bugs."}),
        (
            {"error": False, "type": "single", "joke": "A SQL query walks into a bar."},
            {"setup": "A SQL query walks into a bar.", "punchline": ""},
        ),
        ({"error": True, "message": "No matching joke found"}, None),
        ({"error": False, "type": "twopart", "setup": "", "delivery": "x"}, None),
    ],
)
def test_parse(payload, expected):
    assert parse(payload) == expected


def make(tmp_path, clock, fetch, day=date(2026, 12, 18)):
    calls = []

    def counted():
        calls.append(1)
        return fetch()

    pun = DailyPun(tmp_path / "pun.json", fetch=counted, today=lambda: day, clock=clock)
    pun.calls = calls
    return pun


def settle(pun):
    if pun._thread:
        pun._thread.join()


def test_fetches_once_a_day_and_caches(tmp_path):
    clock = Clock()
    pun = make(tmp_path, clock, lambda: TWO_PART)
    first = pun.current()
    assert first == fallback(date(2026, 12, 18)) | {"source": ""}
    settle(pun)
    assert pun.current() == {
        "setup": "Why do programmers prefer dark mode?",
        "punchline": "Bugs.",
        "source": SOURCE_URL,
    }
    assert pun.current()["punchline"] == "Bugs."
    assert len(pun.calls) == 1
    assert json.loads((tmp_path / "pun.json").read_text())["date"] == "2026-12-18"
    pun.today = lambda: date(2026, 12, 19)
    pun.current()
    settle(pun)
    assert len(pun.calls) == 2


def test_failed_fetch_falls_back_and_retries_after_an_hour(tmp_path):
    clock = Clock()

    def offline():
        raise OSError("network unreachable")

    pun = make(tmp_path, clock, offline)
    assert pun.current()["source"] == ""
    settle(pun)
    pun.current()
    settle(pun)
    assert len(pun.calls) == 1
    clock.now += 3600
    pun.current()
    settle(pun)
    assert len(pun.calls) == 2


def test_fallback_changes_daily_and_stays_on_topic():
    assert fallback(date(2026, 12, 18)) != fallback(date(2026, 12, 19))
    assert len(FALLBACK) >= 7
