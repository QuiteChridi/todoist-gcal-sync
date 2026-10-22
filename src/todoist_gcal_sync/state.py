"""The SQLite state store: sync tokens, the task↔event mapping, and the
last-synced snapshot of each task and each event."""

import sqlite3
from typing import Literal, Self

from todoist_gcal_sync import snapshot
from todoist_gcal_sync.domain import Event, HistoryCopy, Task

Side = Literal["todoist", "calendar"]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sync_tokens (
    side  TEXT PRIMARY KEY,
    token TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rules (
    id          INTEGER PRIMARY KEY CHECK (id = 1),
    fingerprint TEXT NOT NULL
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
CREATE TABLE IF NOT EXISTS history_copies (
    event_id   TEXT PRIMARY KEY,
    task_id    TEXT NOT NULL,
    occurrence TEXT NOT NULL,
    snapshot   TEXT NOT NULL,
    UNIQUE (task_id, occurrence)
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

    def rules_fingerprint(self) -> str | None:
        """The fingerprint of the rules the sync tokens were advanced under."""
        row = self._conn.execute("SELECT fingerprint FROM rules").fetchone()
        return None if row is None else row[0]

    def set_sync_tokens(self, todoist: str, calendar: str, rules_fingerprint: str) -> None:
        with self._conn:
            self._conn.execute("INSERT OR REPLACE INTO rules (id, fingerprint) VALUES (1, ?)", (rules_fingerprint,))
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

    def history_occurrences(self, task_id: str) -> set[str]:
        """The occurrences of the task that already have a history copy,
        each named by the start of its copy."""
        rows = self._conn.execute("SELECT occurrence FROM history_copies WHERE task_id = ?", (task_id,))
        return {row[0] for row in rows}

    def record_history_copy(self, task_id: str, occurrence: str, event: Event) -> None:
        """Store a history copy after its insert was confirmed. A history copy
        belongs to its task but outlives the task's live event."""
        assert event.id is not None
        with self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO history_copies (event_id, task_id, occurrence, snapshot) VALUES (?, ?, ?, ?)",
                (event.id, task_id, occurrence, snapshot.dumps(event)),
            )

    def history_copy(self, event_id: str) -> HistoryCopy | None:
        """The history copy with this event id as last written, or None if
        the event is not a history copy."""
        row = self._conn.execute(
            "SELECT task_id, occurrence, snapshot FROM history_copies WHERE event_id = ?", (event_id,)
        ).fetchone()
        return None if row is None else HistoryCopy(row[0], row[1], snapshot.event_from(row[2]))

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

