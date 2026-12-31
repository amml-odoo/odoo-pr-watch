from pathlib import Path

import pytest

from prwatch import systemd
from prwatch.config import Config, ConfigError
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
    query = 'is:pr label:"needs review" \\ é\n'
    config = Config(author_query=query, task_url='https://x/"{task_id}"', db_path=tmp_path / "db.sqlite")
    path = tmp_path / "config.toml"
    path.write_text(config.to_toml())
    assert Config.load(path) == config


def test_save_keeps_only_changed_values(tmp_path):
    path = tmp_path / "nested" / "config.toml"
    Config(stale_review_days=5, review_query="").save(path)
    assert path.read_text() == 'review_query = ""\nstale_review_days = 5\n'
    assert Config.load(path) == Config(stale_review_days=5, review_query="")


def test_every_invalid_field_is_reported():
    with pytest.raises(ConfigError) as caught:
        Config.from_mapping({"active_minutes": 0, "idle_minutes": "10", "author_query": " ", "port": True})
    assert caught.value.errors == {
        "active_minutes": "must be between 1 and 60",
        "idle_minutes": "must be a whole number",
        "author_query": "cannot be empty",
        "port": "must be a whole number",
    }


@pytest.mark.parametrize(
    ("values", "field", "message"),
    [
        ({"active_minutes": 10, "idle_minutes": 5}, "idle_minutes", "must be at least the interval while checks run"),
        ({"task_url": "https://x/{id}"}, "task_url", "only {task_id} may appear between braces"),
        ({"task_url": "https://x/tasks"}, "task_url", "must contain {task_id}"),
    ],
)
def test_settings_are_checked_together(values, field, message):
    with pytest.raises(ConfigError) as caught:
        Config.from_mapping(values)
    assert caught.value.errors == {field: message}


def test_empty_task_url_and_queries_are_allowed():
    config = Config.from_mapping({"task_url": "", "assignee_query": "", "review_query": ""})
    assert (config.task_url, config.review_query) == ("", "")


def test_describe_lists_installation_settings_as_read_only():
    described = {item["key"]: item for item in Config().describe()}
    assert [key for key, item in described.items() if not item["editable"]] == ["port", "db_path"]
    assert described["active_minutes"] | {"label": None, "hint": None} == {
        "key": "active_minutes",
        "type": "number",
        "value": 5,
        "default": 5,
        "label": None,
        "hint": None,
        "section": "Schedule",
        "editable": True,
        "required": False,
        "min": 1,
        "max": 60,
        "choices": [],
    }


def test_update_timer_rewrites_installed_timer_only(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(systemd, "UNIT_DIR", tmp_path)
    monkeypatch.setattr(systemd, "_systemctl", lambda *args, **kwargs: calls.append(args))
    assert systemd.update_timer(Config(active_minutes=9)) is False
    (tmp_path / systemd.POLL_TIMER).write_text("old")
    assert systemd.update_timer(Config(active_minutes=9)) is True
    assert "OnUnitActiveSec=9min" in (tmp_path / systemd.POLL_TIMER).read_text()
    assert calls == [("daemon-reload",), ("restart", systemd.POLL_TIMER)]


def test_units_use_auto_polling_at_the_active_interval():
    units = render_units(Config(active_minutes=7), python="/venv/bin/python", path_env="/usr/bin")
    assert "ExecStart=/venv/bin/python -m prwatch poll --auto" in units["prwatch-poll.service"]
    assert "KillMode=process" in units["prwatch-poll.service"]
    assert "OnUnitActiveSec=7min" in units["prwatch-poll.timer"]


def test_theme_accepts_only_listed_choices():
    assert Config.from_mapping({"theme": "dark"}).theme == "dark"
    with pytest.raises(ConfigError) as error:
        Config.from_mapping({"theme": "solarized"})
    assert error.value.errors["theme"] == "must be one of auto, light, dark"


def test_theme_is_described_as_a_choice():
    theme = next(field for field in Config().describe() if field["key"] == "theme")
    assert theme["type"] == "choice"
    assert theme["choices"][0] == {"value": "auto", "label": "Match system"}
    assert {"value": "dark", "label": "Dark"} in theme["choices"]


def test_layout_accepts_only_listed_choices():
    assert Config.from_mapping({"layout": "reviewer"}).layout == "reviewer"
    with pytest.raises(ConfigError) as error:
        Config.from_mapping({"layout": "top"})
    assert error.value.errors["layout"] == "must be one of author, reviewer"


def test_review_order_accepts_only_listed_choices():
    assert Config.from_mapping({"review_order": "quick"}).review_order == "quick"
    with pytest.raises(ConfigError) as error:
        Config.from_mapping({"review_order": "newest"})
    assert error.value.errors["review_order"] == "must be one of oldest, quick"
