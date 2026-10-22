"""The SQLite state store: sync tokens, the task↔event mapping, and the
last-synced snapshot of each task and each event."""

import json
import sqlite3
from dataclasses import asdict
from datetime import date, datetime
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

    def synced_event(self, task_id: str) -> Event | None:
        """The task's event as it was last written, or None if it has none."""
        row = self._conn.execute(
            "SELECT s.snapshot FROM mappings m JOIN event_snapshots s ON s.event_id = m.event_id"
            " WHERE m.task_id = ?",
            (task_id,),
        ).fetchone()
        return None if row is None else _event_from_json(row[0])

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

    def synced_task(self, task_id: str) -> Task | None:
        """The task as it was when its event was last written, or None."""
        row = self._conn.execute("SELECT snapshot FROM task_snapshots WHERE task_id = ?", (task_id,)).fetchone()
        return None if row is None else _task_from_json(row[0])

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


def _to_json(snapshot: Task | Event) -> str:
    def encode(value: Any) -> Any:
        if isinstance(value, date):  # datetimes too
            return value.isoformat()
        raise TypeError(f"cannot store {type(value).__name__} in a snapshot")

    return json.dumps(asdict(snapshot), default=encode, sort_keys=True)


def _task_from_json(snapshot: str) -> Task:
    fields = json.loads(snapshot)
    for key in ("due_datetime", "updated_at"):
        if fields[key] is not None:
            fields[key] = datetime.fromisoformat(fields[key])
    # Snapshots written before ticket 06 have no `due_date` or `is_deleted`;
    # the missing fields take their defaults.
    if fields.get("due_date") is not None:
        fields["due_date"] = date.fromisoformat(fields["due_date"])
    return Task(**fields)


def _event_from_json(snapshot: str) -> Event:
    fields = json.loads(snapshot)
    for key in ("start", "end"):
        value: str = fields[key]
        fields[key] = datetime.fromisoformat(value) if "T" in value else date.fromisoformat(value)
    if fields["updated"] is not None:
        fields["updated"] = datetime.fromisoformat(fields["updated"])
    return Event(**fields)
