"""Domain types shared by the sync engine and the ports."""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Task:
    """A Todoist task, as the Todoist port reports it."""

    id: str
    content: str
    due_datetime: datetime | None = None
    duration_minutes: int | None = None
    updated_at: datetime | None = None


@dataclass(frozen=True)
class Event:
    """An event in the "Todoist" calendar.

    `id`, `etag` and `updated` are assigned by the calendar; an event that
    hasn't been inserted yet has them unset.
    """

    summary: str
    start: datetime
    end: datetime
    todoist_id: str | None = None
    id: str | None = None
    etag: str | None = None
    updated: datetime | None = None


@dataclass(frozen=True)
class TaskChanges:
    tasks: list[Task]
    sync_token: str


@dataclass(frozen=True)
class EventChanges:
    events: list[Event]
    sync_token: str


@dataclass(frozen=True)
class SyncTokenExpired:
    """The calendar no longer accepts the sync token; a full listing is needed."""
