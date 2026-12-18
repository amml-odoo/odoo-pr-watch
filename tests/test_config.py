from pathlib import Path

import pytest

from prwatch.config import Config
from prwatch.systemd import render_units


def test_missing_file_gives_defaults(tmp_path):
    assert Config.load(tmp_path / "absent.toml") == Config()


def test_loads_values_and_expands_paths(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('active_minutes = 2\nreview_query = ""\ndb_path = "~/x.db"\n')
    config = Config.load(path)
    assert (config.active_minutes, config.review_query) == (2, "")
    assert config.db_path == Path.home() / "x.db"


def test_unknown_keys_are_rejected(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("intervall = 5\n")
    with pytest.raises(ValueError, match="intervall"):
        Config.load(path)


def test_to_toml_round_trips(tmp_path):
    config = Config(task_url='https://x/"{task_id}"', db_path=tmp_path / "db.sqlite")
    path = tmp_path / "config.toml"
    path.write_text(config.to_toml())
    assert Config.load(path) == config


def test_units_use_auto_polling_at_the_active_interval():
    units = render_units(Config(active_minutes=7), python="/venv/bin/python", path_env="/usr/bin")
    assert "ExecStart=/venv/bin/python -m prwatch poll --auto" in units["prwatch-poll.service"]
    assert "KillMode=process" in units["prwatch-poll.service"]
    assert "OnUnitActiveSec=7min" in units["prwatch-poll.timer"]
