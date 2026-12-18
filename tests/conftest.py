from collections.abc import Iterator

import pytest
from factories import Clock, FakeSource, RecordingNotifier

from prwatch.config import Config
from prwatch.poller import Poller
from prwatch.store import Store


@pytest.fixture
def config(tmp_path) -> Config:
    return Config(db_path=tmp_path / "prwatch.db", review_query="is:pr is:open review-requested:@me")


@pytest.fixture
def store(config) -> Iterator[Store]:
    with Store(config.db_path) as store:
        yield store


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def source() -> FakeSource:
    return FakeSource()


@pytest.fixture
def notifier() -> RecordingNotifier:
    return RecordingNotifier()


@pytest.fixture
def poller(config, store, source, notifier, clock) -> Poller:
    return Poller(config, store, source, notifier, clock)
