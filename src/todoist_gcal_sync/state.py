"""The SQLite state store: the calendar and Todoist account it belongs to,
sync tokens, the task↔event mapping, and the last-synced snapshot of each
task and each event."""

import sqlite3
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Literal, Self

from todoist_gcal_sync import snapshot
from todoist_gcal_sync.domain import Event, HistoryCopy, Identity, Task

Side = Literal["todoist", "calendar"]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS identity (
    id              INTEGER PRIMARY KEY CHECK (id = 1),
    calendar_id     TEXT NOT NULL,
    todoist_user_id TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sync_tokens (
    side  TEXT PRIMARY KEY,
    token TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rules (
    id          INTEGER PRIMARY KEY CHECK (id = 1),
    fingerprint TEXT NOT NULL,
    timezone    TEXT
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
    event_id     TEXT PRIMARY KEY,
    task_id      TEXT NOT NULL,
    occurrence   TEXT NOT NULL,
    snapshot     TEXT NOT NULL,
    title        TEXT NOT NULL,
    completed_at TEXT NOT NULL,
    UNIQUE (task_id, occurrence)
);
"""

_LEGACY_COMPLETED_PREFIX = "✓ "
"""The completed prefix of every history copy written before it could be
configured."""


@dataclass(frozen=True)
class Synced:
    """A mapped task and its event, as the last confirmed write left them."""

    task: Task
    event: Event


class StateStore:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn
        self._conn.executescript(_SCHEMA)
        self._add_history_copy_titles()
        self._add_rules_timezone()

    @classmethod
    def open(cls, path: str) -> Self:
        return cls(sqlite3.connect(path))

    def identity(self) -> Identity | None:
        """The calendar and Todoist account the state belongs to, or None
        when none is recorded yet: a new store, or one from before the
        identity was recorded."""
        row = self._conn.execute("SELECT calendar_id, todoist_user_id FROM identity").fetchone()
        return None if row is None else Identity(*row)

    def record_identity(self, identity: Identity) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO identity (id, calendar_id, todoist_user_id) VALUES (1, ?, ?)",
                (identity.calendar_id, identity.todoist_user_id),
            )

    def sync_token(self, side: Side) -> str | None:
        row = self._conn.execute("SELECT token FROM sync_tokens WHERE side = ?", (side,)).fetchone()
        return None if row is None else row[0]

    def rules_fingerprint(self) -> str | None:
        """The fingerprint of the rules the sync tokens were advanced under."""
        row = self._conn.execute("SELECT fingerprint FROM rules").fetchone()
        return None if row is None else row[0]

    def timezone(self) -> str | None:
        """The Todoist account's time zone the sync tokens were advanced
        under, or None if none was recorded: a new store, or one from before
        the zone was recorded."""
        row = self._conn.execute("SELECT timezone FROM rules").fetchone()
        return None if row is None else row[0]

    def set_sync_tokens(
        self, todoist: str, calendar: str, rules_fingerprint: str, timezone: str
    ) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO rules (id, fingerprint, timezone) VALUES (1, ?, ?)",
                (rules_fingerprint, timezone),
            )
            self._conn.executemany(
                "INSERT OR REPLACE INTO sync_tokens (side, token) VALUES (?, ?)",
                [("todoist", todoist), ("calendar", calendar)],
            )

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

    def record_history_copy(self, copy: HistoryCopy) -> None:
        """Store a history copy after its write was confirmed. A history copy
        belongs to its task but outlives the task's live event."""
        assert copy.event.id is not None
        with self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO history_copies"
                " (event_id, task_id, occurrence, snapshot, title, completed_at) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    copy.event.id,
                    copy.task_id,
                    copy.occurrence,
                    snapshot.dumps(copy.event),
                    copy.title,
                    copy.completed_at.isoformat(),
                ),
            )

    def history_copies(self) -> list[HistoryCopy]:
        """Every history copy as last written."""
        rows = self._conn.execute(
            "SELECT task_id, occurrence, snapshot, title, completed_at FROM history_copies"
        ).fetchall()
        return [
            HistoryCopy(
                task_id,
                occurrence,
                snapshot.event_from(text),
                title,
                datetime.fromisoformat(completed_at),
            )
            for task_id, occurrence, text, title, completed_at in rows
        ]

    def synced(self) -> dict[str, Synced]:
        """The snapshots of every mapped task and its event, by task id."""
        rows = self._conn.execute(
            "SELECT m.task_id, t.snapshot, e.snapshot FROM mappings m"
            " JOIN task_snapshots t ON t.task_id = m.task_id"
            " JOIN event_snapshots e ON e.event_id = m.event_id"
        ).fetchall()
        return {
            task_id: Synced(snapshot.task_from(task), snapshot.event_from(event))
            for task_id, task, event in rows
        }

    def _add_history_copy_titles(self) -> None:
        """Give history copies stored before they kept their title and
        completion a value for both: the title they show without the prefix
        they were written with, and their last write as the completion, which
        was at most a cycle after it."""
        columns = {row[1] for row in self._conn.execute("PRAGMA table_info(history_copies)")}
        if "title" in columns:
            return
        with self._conn:
            self._conn.execute(
                "ALTER TABLE history_copies ADD COLUMN title TEXT NOT NULL DEFAULT ''"
            )
            self._conn.execute(
                "ALTER TABLE history_copies ADD COLUMN completed_at TEXT NOT NULL DEFAULT ''"
            )
            for event_id, text in self._conn.execute(
                "SELECT event_id, snapshot FROM history_copies"
            ).fetchall():
                event = snapshot.event_from(text)
                self._conn.execute(
                    "UPDATE history_copies SET title = ?, completed_at = ? WHERE event_id = ?",
                    (
                        event.summary.removeprefix(_LEGACY_COMPLETED_PREFIX),
                        _last_written(event).isoformat(),
                        event_id,
                    ),
                )

    def _add_rules_timezone(self) -> None:
        """Give a store from before the zone was recorded the column, empty:
        its next cycle reads all of Todoist once."""
        columns = {row[1] for row in self._conn.execute("PRAGMA table_info(rules)")}
        if "timezone" not in columns:
            with self._conn:
                self._conn.execute("ALTER TABLE rules ADD COLUMN timezone TEXT")

    def mappings(self) -> dict[str, str]:
        """Every mapping, as task id → event id."""
        return dict(self._conn.execute("SELECT task_id, event_id FROM mappings").fetchall())

    def forget_task(self, task_id: str) -> None:
        """Drop the mapping and both snapshots after the task's event was deleted."""
        with self._conn:
            row = self._conn.execute(
                "SELECT event_id FROM mappings WHERE task_id = ?", (task_id,)
            ).fetchone()
            self._conn.execute("DELETE FROM mappings WHERE task_id = ?", (task_id,))
            self._conn.execute("DELETE FROM task_snapshots WHERE task_id = ?", (task_id,))
            if row is not None:
                self._conn.execute("DELETE FROM event_snapshots WHERE event_id = ?", (row[0],))


def _last_written(event: Event) -> datetime:
    """When the event was last written, or else the start of its occurrence."""
    if event.updated is not None:
        return event.updated
    if isinstance(event.start, datetime):
        return event.start
    assert isinstance(event.start, date)
    return datetime.combine(event.start, datetime.min.time(), tzinfo=UTC)
