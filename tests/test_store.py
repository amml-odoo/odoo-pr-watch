import sqlite3

from prwatch.store import MIGRATIONS, Store

LEGACY_SCHEMA = MIGRATIONS[0]


def test_fresh_database_is_fully_migrated(tmp_path):
    with Store(tmp_path / "new.db") as store:
        assert store.schema_version == len(MIGRATIONS)


def test_legacy_database_is_upgraded_in_place(tmp_path):
    path = tmp_path / "legacy.db"
    con = sqlite3.connect(path)
    con.executescript(LEGACY_SCHEMA)
    con.execute(
        "INSERT INTO prs (id, repo, number, title, url, review, reviewers, open) "
        "VALUES ('PR_1', 'acme/shop', 1, 'Old', 'u', 'approved', '[]', 1)"
    )
    con.commit()
    con.close()

    with Store(path) as store:
        assert store.schema_version == len(MIGRATIONS)
        [row] = store.open_pull_requests()
        assert (row["title"], row["role"], row["snooze"]) == ("Old", "author", None)
        columns = {info[1] for info in store.con.execute("PRAGMA table_info(prs)")}
        assert {"review_decision", "fingerprint", "behind_by", "tasks", "additions", "review_sha"} <= columns
        assert {"back_commits", "back_reply_from", "back_reply_at", "back_reply_url"} <= columns
        assert not {"review", "task_id", "task_ids"} & columns
        assert row["tasks"] == []
        tables = {name for (name,) in store.con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert "nudges" in tables
        assert "reminders" not in tables


def test_reopening_store_does_not_rerun_migrations(tmp_path):
    path = tmp_path / "db.db"
    Store(path).close()
    with Store(path) as store:
        assert store.schema_version == len(MIGRATIONS)


def test_snooze_requires_an_open_pull_request(store):
    assert store.snooze("missing", None, "2026-12-17T00:00:00Z") is False
