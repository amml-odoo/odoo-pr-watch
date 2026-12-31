import json
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Any

from prwatch.models import Action, CheckState, PullRequest, Role

MIGRATIONS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS prs (
        id TEXT PRIMARY KEY, repo TEXT, number INTEGER, title TEXT, url TEXT, is_draft INTEGER,
        mergeable TEXT, review TEXT, reviewers TEXT, head_sha TEXT, base_ref TEXT, head_ref TEXT, action TEXT,
        open INTEGER NOT NULL DEFAULT 1, closed_as TEXT, created_at TEXT, updated_at TEXT,
        first_seen TEXT, last_seen TEXT
    );
    CREATE TABLE IF NOT EXISTS checks (
        pr_id TEXT, sha TEXT, name TEXT, state TEXT, url TEXT, finished_at TEXT,
        PRIMARY KEY (pr_id, sha, name)
    );
    CREATE TABLE IF NOT EXISTS events (
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, pr_id TEXT, kind TEXT, message TEXT
    );
    CREATE TABLE IF NOT EXISTS polls (
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, ok INTEGER, error TEXT, pr_count INTEGER
    )
    """,
    """
    ALTER TABLE prs RENAME COLUMN review TO review_decision;
    ALTER TABLE prs ADD COLUMN role TEXT NOT NULL DEFAULT 'author';
    ALTER TABLE prs ADD COLUMN author TEXT;
    ALTER TABLE prs ADD COLUMN merge_state TEXT;
    ALTER TABLE prs ADD COLUMN task_id TEXT;
    ALTER TABLE prs ADD COLUMN unresolved_threads INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE prs ADD COLUMN unresolved_url TEXT;
    ALTER TABLE prs ADD COLUMN requested_me_at TEXT;
    ALTER TABLE prs ADD COLUMN behind_by INTEGER;
    ALTER TABLE prs ADD COLUMN fingerprint TEXT;
    CREATE TABLE snoozes (pr_id TEXT PRIMARY KEY, until TEXT, fingerprint TEXT, created_at TEXT NOT NULL)
    """,
    """
    ALTER TABLE prs ADD COLUMN task_ids TEXT NOT NULL DEFAULT '[]';
    ALTER TABLE prs DROP COLUMN task_id
    """,
    """
    ALTER TABLE prs DROP COLUMN task_ids;
    ALTER TABLE prs ADD COLUMN tasks TEXT NOT NULL DEFAULT '[]'
    """,
    """
    ALTER TABLE prs ADD COLUMN requested_teams TEXT NOT NULL DEFAULT '[]'
    """,
    """
    ALTER TABLE prs ADD COLUMN reply_from TEXT;
    ALTER TABLE prs ADD COLUMN reply_at TEXT;
    ALTER TABLE prs ADD COLUMN reply_url TEXT;
    CREATE TABLE reminders (
        pr_id TEXT NOT NULL, login TEXT NOT NULL, at TEXT NOT NULL, url TEXT, PRIMARY KEY (pr_id, login)
    )
    """,
    """
    ALTER TABLE prs ADD COLUMN changed_at TEXT
    """,
    """
    ALTER TABLE reminders RENAME TO nudges
    """,
    """
    ALTER TABLE prs ADD COLUMN additions INTEGER;
    ALTER TABLE prs ADD COLUMN deletions INTEGER;
    ALTER TABLE prs ADD COLUMN changed_files INTEGER;
    ALTER TABLE prs ADD COLUMN review_sha TEXT;
    ALTER TABLE prs ADD COLUMN review_at TEXT;
    ALTER TABLE prs ADD COLUMN back_commits INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE prs ADD COLUMN back_reply_from TEXT;
    ALTER TABLE prs ADD COLUMN back_reply_at TEXT;
    ALTER TABLE prs ADD COLUMN back_reply_url TEXT
    """,
    """
    ALTER TABLE checks ADD COLUMN ignored INTEGER NOT NULL DEFAULT 0
    """,
    """
    ALTER TABLE prs ADD COLUMN head_at TEXT
    """,
    """
    ALTER TABLE prs ADD COLUMN snapshot TEXT;
    ALTER TABLE prs ADD COLUMN change_log TEXT NOT NULL DEFAULT '[]'
    """,
    """
    ALTER TABLE checks ADD COLUMN by_author INTEGER NOT NULL DEFAULT 0
    """,
    """
    ALTER TABLE prs ADD COLUMN my_threads TEXT
    """,
    """
    CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)
    """,
)

DASHBOARD_COLUMNS = (
    "id",
    "role",
    "repo",
    "number",
    "title",
    "url",
    "author",
    "is_draft",
    "base_ref",
    "action",
    "tasks",
    "unresolved_threads",
    "unresolved_url",
    "requested_me_at",
    "requested_teams",
    "reply_from",
    "reply_at",
    "reply_url",
    "changed_at",
    "change_log",
    "behind_by",
    "reviewers",
    "updated_at",
    "head_sha",
    "head_at",
    "additions",
    "deletions",
    "changed_files",
    "review_sha",
    "review_at",
    "back_commits",
    "back_reply_from",
    "back_reply_at",
    "back_reply_url",
    "my_threads",
)


NESTED_FIELDS = (
    "checks",
    "reviewers",
    "tasks",
    "requested_teams",
    "awaiting_reply",
    "my_review",
    "back_to_you",
    "ignore_marker",
    "my_threads",
)


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(path, timeout=30, isolation_level=None)
        self.con.row_factory = sqlite3.Row
        self.con.execute("PRAGMA journal_mode = WAL")
        self._migrate()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        self.con.close()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        self.con.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.con.execute("ROLLBACK")
            raise
        self.con.execute("COMMIT")

    @property
    def schema_version(self) -> int:
        return self.con.execute("PRAGMA user_version").fetchone()[0]

    def _migrate(self) -> None:
        if self.schema_version >= len(MIGRATIONS):
            return
        with self.transaction():
            current = self.schema_version
            for number, script in enumerate(MIGRATIONS[current:], start=current + 1):
                for statement in filter(None, (part.strip() for part in script.split(";"))):
                    self.con.execute(statement)
                self.con.execute(f"PRAGMA user_version = {number}")

    def known_prs(self) -> dict[str, sqlite3.Row]:
        return {row["id"]: row for row in self.con.execute("SELECT * FROM prs")}

    def check_states(self, pr_id: str, sha: str) -> dict[str, CheckState]:
        rows = self.con.execute("SELECT name, state FROM checks WHERE pr_id = ? AND sha = ?", (pr_id, sha))
        return {row["name"]: CheckState(row["state"]) for row in rows}

    def ignored_checks(self, pr_id: str, sha: str) -> set[str]:
        rows = self.con.execute("SELECT name FROM checks WHERE pr_id = ? AND sha = ? AND ignored = 1", (pr_id, sha))
        return {row["name"] for row in rows}

    def shared_ignores(self, pr_id: str) -> tuple[Any, set[str]] | None:
        row = self.open_pull_request(pr_id)
        if row is None:
            return None
        rows = self.con.execute(
            "SELECT name FROM checks WHERE pr_id = ? AND sha = ? AND (ignored = 1 OR by_author = 1)",
            (pr_id, row["head_sha"]),
        )
        return row, {item["name"] for item in rows}

    def set_check_ignored(self, pr_id: str, name: str, ignored: bool) -> bool:
        failed = tuple(state.value for state in CheckState if state.failed)
        cursor = self.con.execute(
            f"""
            UPDATE checks SET ignored = ?
            WHERE pr_id = ? AND name = ? AND sha = (SELECT head_sha FROM prs WHERE id = ? AND open = 1)
              AND (? = 0 OR state IN ({", ".join("?" * len(failed))}))
            """,
            (int(ignored), pr_id, name, pr_id, int(ignored), *failed),
        )
        return cursor.rowcount > 0

    def save_pull_request(
        self,
        pr: PullRequest,
        action: Action,
        fingerprint: str,
        now: str,
        snapshot: dict[str, Any] | None = None,
        change_log: Sequence[dict[str, Any]] = (),
        changed: bool = True,
    ) -> None:
        reviewers = json.dumps([asdict(reviewer) for reviewer in pr.reviewers])
        reply = pr.awaiting_reply
        back = pr.back_to_you
        back_reply = back.reply if back else None
        self.con.execute(
            """
            INSERT INTO prs (id, role, repo, number, title, url, author, is_draft, mergeable, merge_state,
                review_decision, reviewers, head_sha, head_at, base_ref, head_ref, action, tasks, unresolved_threads,
                unresolved_url, requested_me_at, requested_teams, reply_from, reply_at, reply_url, behind_by,
                additions, deletions, changed_files, review_sha, review_at, back_commits, back_reply_from,
                back_reply_at, back_reply_url, my_threads,
                fingerprint, changed_at, snapshot, change_log, open, closed_as, created_at, updated_at, first_seen,
                last_seen)
            VALUES (:id, :role, :repo, :number, :title, :url, :author, :is_draft, :mergeable, :merge_state,
                :review_decision, :reviewers, :head_sha, :head_at, :base_ref, :head_ref, :action, :tasks,
                :unresolved_threads, :unresolved_url, :requested_me_at, :requested_teams, :reply_from, :reply_at,
                :reply_url, :behind_by, :additions, :deletions, :changed_files, :review_sha, :review_at,
                :back_commits, :back_reply_from, :back_reply_at, :back_reply_url, :my_threads,
                :fingerprint, :now, :snapshot, :change_log, 1, NULL, :created_at, :updated_at, :now, :now)
            ON CONFLICT (id) DO UPDATE SET
                role = excluded.role, title = excluded.title, author = excluded.author,
                is_draft = excluded.is_draft, mergeable = excluded.mergeable, merge_state = excluded.merge_state,
                review_decision = excluded.review_decision, reviewers = excluded.reviewers,
                head_sha = excluded.head_sha, head_at = excluded.head_at, base_ref = excluded.base_ref,
                head_ref = excluded.head_ref,
                action = excluded.action, tasks = excluded.tasks,
                unresolved_threads = excluded.unresolved_threads, unresolved_url = excluded.unresolved_url,
                requested_me_at = excluded.requested_me_at,
                requested_teams = excluded.requested_teams, reply_from = excluded.reply_from,
                reply_at = excluded.reply_at, reply_url = excluded.reply_url, behind_by = excluded.behind_by,
                additions = excluded.additions, deletions = excluded.deletions,
                changed_files = excluded.changed_files, review_sha = excluded.review_sha,
                review_at = excluded.review_at, back_commits = excluded.back_commits,
                back_reply_from = excluded.back_reply_from, back_reply_at = excluded.back_reply_at,
                back_reply_url = excluded.back_reply_url, my_threads = excluded.my_threads,
                changed_at = CASE WHEN :changed THEN excluded.changed_at ELSE prs.changed_at END,
                fingerprint = excluded.fingerprint, snapshot = excluded.snapshot, change_log = excluded.change_log,
                open = 1, closed_as = NULL,
                updated_at = excluded.updated_at, last_seen = excluded.last_seen
            """,
            {
                **{key: value for key, value in asdict(pr).items() if key not in NESTED_FIELDS},
                "reviewers": reviewers,
                "action": action,
                "tasks": json.dumps([asdict(task) for task in pr.tasks]),
                "requested_teams": json.dumps(pr.requested_teams),
                "reply_from": reply.login if reply else None,
                "reply_at": reply.at if reply else None,
                "reply_url": reply.url if reply else None,
                "review_sha": pr.my_review.sha if pr.my_review else None,
                "review_at": pr.my_review.at if pr.my_review else None,
                "back_commits": int(bool(back and back.commits)),
                "back_reply_from": back_reply.login if back_reply else None,
                "back_reply_at": back_reply.at if back_reply else None,
                "back_reply_url": back_reply.url if back_reply else None,
                "my_threads": json.dumps(asdict(pr.my_threads)) if pr.my_threads else None,
                "fingerprint": fingerprint,
                "snapshot": json.dumps(snapshot) if snapshot else None,
                "change_log": json.dumps(list(change_log)),
                "changed": int(changed),
                "now": now,
            },
        )
        for check in pr.checks:
            self.con.execute(
                """
                INSERT INTO checks (pr_id, sha, name, state, url, finished_at, by_author) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (pr_id, sha, name) DO UPDATE SET state = excluded.state, url = excluded.url,
                    by_author = excluded.by_author,
                    finished_at = CASE WHEN excluded.state != checks.state THEN excluded.finished_at
                                       ELSE checks.finished_at END
                """,
                (
                    pr.id,
                    pr.head_sha,
                    check.name,
                    check.state,
                    check.url,
                    now if check.state.final else None,
                    int(check.by_author),
                ),
            )
        self.con.execute("DELETE FROM checks WHERE pr_id = ? AND sha != ?", (pr.id, pr.head_sha))

    def close_pull_request(self, pr_id: str, closed_as: str, now: str) -> None:
        self.con.execute("UPDATE prs SET open = 0, closed_as = ?, last_seen = ? WHERE id = ?", (closed_as, now, pr_id))
        self.unsnooze(pr_id)

    def add_event(self, now: str, pr_id: str | None, kind: str, message: str) -> None:
        self.con.execute(
            "INSERT INTO events (ts, pr_id, kind, message) VALUES (?, ?, ?, ?)", (now, pr_id, kind, message)
        )

    def record_poll(self, now: str, *, ok: bool, error: str | None = None, pr_count: int = 0) -> None:
        self.con.execute(
            "INSERT INTO polls (ts, ok, error, pr_count) VALUES (?, ?, ?, ?)", (now, int(ok), error, pr_count)
        )

    def meta(self, key: str) -> str | None:
        row = self.con.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None

    def set_meta(self, key: str, value: str) -> None:
        self.con.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value))

    def has_polled(self) -> bool:
        return self.con.execute("SELECT 1 FROM polls LIMIT 1").fetchone() is not None

    def last_poll(self) -> dict[str, Any] | None:
        row = self.con.execute("SELECT ts, ok, error, pr_count FROM polls ORDER BY id DESC LIMIT 1").fetchone()
        return dict(row) if row else None

    def recent_polls(self, limit: int) -> list[dict[str, Any]]:
        rows = self.con.execute("SELECT ts, ok, error FROM polls ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(row) for row in rows]

    def prune(self, before: str) -> int:
        closed = "SELECT id FROM prs WHERE open = 0 AND last_seen < ?"
        statements = (
            f"DELETE FROM checks WHERE pr_id IN ({closed})",
            f"DELETE FROM nudges WHERE pr_id IN ({closed})",
            f"DELETE FROM snoozes WHERE pr_id IN ({closed})",
            "DELETE FROM prs WHERE open = 0 AND last_seen < ?",
            "DELETE FROM events WHERE ts < ?",
            "DELETE FROM polls WHERE ts < ? AND id != (SELECT MAX(id) FROM polls WHERE ok = 1)",
        )
        return sum(self.con.execute(statement, (before,)).rowcount for statement in statements)

    def last_successful_poll_at(self) -> str | None:
        row = self.con.execute("SELECT ts FROM polls WHERE ok = 1 ORDER BY id DESC LIMIT 1").fetchone()
        return row["ts"] if row else None

    def awaiting_first_checks(self, pushed_after: str) -> bool:
        row = self.con.execute(
            """
            SELECT 1 FROM prs p WHERE p.open = 1 AND p.role = ? AND p.head_at > ?
              AND NOT EXISTS (SELECT 1 FROM checks c WHERE c.pr_id = p.id AND c.sha = p.head_sha) LIMIT 1
            """,
            (Role.AUTHOR, pushed_after),
        ).fetchone()
        return row is not None

    def has_running_checks(self) -> bool:
        row = self.con.execute(
            """
            SELECT 1 FROM checks c JOIN prs p ON p.id = c.pr_id AND p.head_sha = c.sha
            WHERE p.open = 1 AND p.role = ? AND c.state = ? LIMIT 1
            """,
            (Role.AUTHOR, CheckState.PENDING),
        ).fetchone()
        return row is not None

    def snooze(self, pr_id: str, until: str | None, now: str) -> bool:
        row = self.con.execute("SELECT fingerprint FROM prs WHERE id = ? AND open = 1", (pr_id,)).fetchone()
        if row is None:
            return False
        self.con.execute(
            "INSERT OR REPLACE INTO snoozes (pr_id, until, fingerprint, created_at) VALUES (?, ?, ?, ?)",
            (pr_id, until, None if until else row["fingerprint"], now),
        )
        return True

    def unsnooze(self, pr_id: str) -> None:
        self.con.execute("DELETE FROM snoozes WHERE pr_id = ?", (pr_id,))

    def snooze_for(self, pr_id: str) -> dict[str, Any] | None:
        row = self.con.execute("SELECT until, fingerprint FROM snoozes WHERE pr_id = ?", (pr_id,)).fetchone()
        return dict(row) if row else None

    def open_pull_request(self, pr_id: str) -> sqlite3.Row | None:
        return self.con.execute("SELECT * FROM prs WHERE id = ? AND open = 1", (pr_id,)).fetchone()

    def record_nudge(self, pr_id: str, login: str, at: str, url: str) -> None:
        self.con.execute(
            "INSERT OR REPLACE INTO nudges (pr_id, login, at, url) VALUES (?, ?, ?, ?)", (pr_id, login, at, url)
        )

    def nudges(self) -> dict[str, dict[str, str]]:
        nudges: dict[str, dict[str, str]] = {}
        for row in self.con.execute("SELECT pr_id, login, at FROM nudges"):
            nudges.setdefault(row["pr_id"], {})[row["login"]] = row["at"]
        return nudges

    def open_pull_requests(self) -> list[dict[str, Any]]:
        columns = ", ".join(f"p.{column}" for column in DASHBOARD_COLUMNS)
        rows = self.con.execute(
            f"""
            SELECT {columns}, s.until AS snooze_until, s.pr_id IS NOT NULL AS snoozed
            FROM prs p LEFT JOIN snoozes s ON s.pr_id = p.id
            WHERE p.open = 1 ORDER BY p.updated_at DESC
            """
        ).fetchall()
        checks: dict[str, list[dict[str, Any]]] = {}
        for row in self.con.execute(
            """
            SELECT c.pr_id, c.name, c.state, c.url, c.finished_at, c.ignored, c.by_author FROM checks c
            JOIN prs p ON p.id = c.pr_id AND p.head_sha = c.sha WHERE p.open = 1 ORDER BY c.name
            """
        ):
            check = {key: row[key] for key in ("name", "state", "url")} | {
                "ignored": bool(row["ignored"]),
                "by_author": bool(row["by_author"]),
            }
            checks.setdefault(row["pr_id"], []).append(check)
        nudges = self.nudges()
        prs = []
        for row in rows:
            pr = {key: row[key] for key in DASHBOARD_COLUMNS}
            pr["is_draft"] = bool(pr["is_draft"])
            pr["reviewers"] = json.loads(pr["reviewers"] or "[]")
            pr["tasks"] = json.loads(pr["tasks"])
            pr["requested_teams"] = json.loads(pr["requested_teams"])
            pr["change_log"] = json.loads(pr["change_log"])
            pr["my_threads"] = json.loads(pr["my_threads"]) if pr["my_threads"] else None
            pr["checks"] = checks.get(pr["id"], [])
            pr["nudges"] = nudges.get(pr["id"], {})
            pr["snooze"] = {"until": row["snooze_until"]} if row["snoozed"] else None
            prs.append(pr)
        return prs
