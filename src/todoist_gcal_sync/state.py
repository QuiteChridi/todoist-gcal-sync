"""The SQLite state store: sync tokens, the task↔event mapping, and the
last-synced snapshot of each task and each event."""

import json
import sqlite3
from typing import Any, Literal, Self

from todoist_gcal_sync import snapshot
from todoist_gcal_sync.domain import Event, Task

Side = Literal["todoist", "calendar"]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sync_tokens (
    side  TEXT PRIMARY KEY,
    token TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS mappings (
    task_id  TEXT PRIMARY KEY,
    event_id TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS task_snapshots (
    task_id  TEXT PRIMARY KEY,
    snapshot TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS event_snapshots (
    event_id TEXT PRIMARY KEY,
    snapshot TEXT NOT NULL
);
"""
_VERSION = 1
"""1: snapshot dates are tagged as date or datetime (ticket 07)."""


class StateStore:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn
        self._conn.executescript(_SCHEMA)
        if self._conn.execute("PRAGMA user_version").fetchone()[0] < _VERSION:
            with self._conn:
                _tag_legacy_dates(self._conn)
                self._conn.execute(f"PRAGMA user_version = {_VERSION}")

    @classmethod
    def open(cls, path: str) -> Self:
        return cls(sqlite3.connect(path))

    def sync_token(self, side: Side) -> str | None:
        row = self._conn.execute("SELECT token FROM sync_tokens WHERE side = ?", (side,)).fetchone()
        return None if row is None else row[0]

    def set_sync_tokens(self, todoist: str, calendar: str) -> None:
        with self._conn:
            self._conn.executemany(
                "INSERT OR REPLACE INTO sync_tokens (side, token) VALUES (?, ?)",
                [("todoist", todoist), ("calendar", calendar)],
            )

    def synced_event(self, task_id: str) -> Event | None:
        """The task's event as it was last written, or None if it has none."""
        row = self._conn.execute(
            "SELECT s.snapshot FROM mappings m JOIN event_snapshots s ON s.event_id = m.event_id"
            " WHERE m.task_id = ?",
            (task_id,),
        ).fetchone()
        return None if row is None else snapshot.event_from(row[0])

    def record_synced(self, task: Task, event: Event) -> None:
        """Store the mapping and both snapshots after a confirmed write."""
        assert event.id is not None
        with self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO mappings (task_id, event_id) VALUES (?, ?)",
                (task.id, event.id),
            )
            self._conn.execute(
                "INSERT OR REPLACE INTO task_snapshots (task_id, snapshot) VALUES (?, ?)",
                (task.id, snapshot.dumps(task)),
            )
            self._conn.execute(
                "INSERT OR REPLACE INTO event_snapshots (event_id, snapshot) VALUES (?, ?)",
                (event.id, snapshot.dumps(event)),
            )

    def synced_task(self, task_id: str) -> Task | None:
        """The task as it was when its event was last written, or None."""
        row = self._conn.execute("SELECT snapshot FROM task_snapshots WHERE task_id = ?", (task_id,)).fetchone()
        return None if row is None else snapshot.task_from(row[0])

    def mappings(self) -> dict[str, str]:
        """Every mapping, as task id → event id."""
        return dict(self._conn.execute("SELECT task_id, event_id FROM mappings").fetchall())

    def forget_task(self, task_id: str) -> None:
        """Drop the mapping and both snapshots after the task's event was deleted."""
        with self._conn:
            row = self._conn.execute("SELECT event_id FROM mappings WHERE task_id = ?", (task_id,)).fetchone()
            self._conn.execute("DELETE FROM mappings WHERE task_id = ?", (task_id,))
            self._conn.execute("DELETE FROM task_snapshots WHERE task_id = ?", (task_id,))
            if row is not None:
                self._conn.execute("DELETE FROM event_snapshots WHERE event_id = ?", (row[0],))


def _tag_legacy_dates(conn: sqlite3.Connection) -> None:
    """Rewrite snapshots saved before ticket 07, whose dates and datetimes
    are bare ISO strings, into the tagged form. The old format is known:
    `isoformat()` puts a "T" in every datetime and in no date."""

    def tag(value: str | None) -> Any:
        if value is None:
            return None
        return {"datetime": value} if "T" in value else {"date": value}

    for table, key in (("task_snapshots", "task_id"), ("event_snapshots", "event_id")):
        for row_key, text in conn.execute(f"SELECT {key}, snapshot FROM {table}").fetchall():
            fields = json.loads(text)
            # Fixed on purpose: these are the date fields that existed then.
            for name in ("due_datetime", "due_date", "updated_at", "start", "end", "updated"):
                if name in fields:
                    fields[name] = tag(fields[name])
            conn.execute(
                f"UPDATE {table} SET snapshot = ? WHERE {key} = ?", (json.dumps(fields, sort_keys=True), row_key)
            )
