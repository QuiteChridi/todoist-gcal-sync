"""The SQLite state store: sync tokens, the task↔event mapping, and the
last-synced snapshot of each task and each event."""

import json
import sqlite3
from dataclasses import asdict
from datetime import datetime
from typing import Any, Literal, Self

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


class StateStore:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn
        self._conn.executescript(_SCHEMA)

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

    def event_id_for_task(self, task_id: str) -> str | None:
        row = self._conn.execute("SELECT event_id FROM mappings WHERE task_id = ?", (task_id,)).fetchone()
        return None if row is None else row[0]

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
                (task.id, _to_json(task)),
            )
            self._conn.execute(
                "INSERT OR REPLACE INTO event_snapshots (event_id, snapshot) VALUES (?, ?)",
                (event.id, _to_json(event)),
            )


def _to_json(snapshot: Task | Event) -> str:
    def encode(value: Any) -> Any:
        if isinstance(value, datetime):
            return value.isoformat()
        raise TypeError(f"cannot store {type(value).__name__} in a snapshot")

    return json.dumps(asdict(snapshot), default=encode, sort_keys=True)
