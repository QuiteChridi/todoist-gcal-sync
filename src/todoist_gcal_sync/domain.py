"""Domain types shared by the sync engine and the ports."""

from dataclasses import dataclass, field
from datetime import date, datetime


@dataclass(frozen=True)
class Task:
    """A Todoist task, as the Todoist port reports it.

    A dated task has either `due_datetime` (it has a time) or `due_date` (it
    is date-only), never both.
    """

    id: str
    content: str
    due_datetime: datetime | None = None
    due_date: date | None = None
    duration_minutes: int | None = None
    description: str = ""
    project_id: str | None = None
    labels: tuple[str, ...] = ()
    parent_id: str | None = None
    updated_at: datetime | None = None
    checked: bool = False
    """Completed. A recurring task stays unchecked when an occurrence is completed."""
    completed_at: datetime | None = None
    is_recurring: bool = False
    due_string: str | None = None
    """The due date as Todoist keeps it in words, such as `every day`. For a
    recurring task it is the rule, which a reschedule has to send along."""
    due_lang: str | None = None
    completed_count: int = 0
    """How often the task was completed. Completing an occurrence of a
    recurring task raises it, though the task stays unchecked."""
    is_deleted: bool = False
    """A deleted task is reported as a tombstone: its other fields are blanked
    out and mean nothing."""


@dataclass(frozen=True)
class Project:
    """A Todoist project, which a task names by id."""

    id: str
    name: str
    parent_id: str | None = None
    is_inbox: bool = False
    """The account's Inbox, which Todoist may show under another name."""


@dataclass(frozen=True)
class RecurringCompletion:
    """An occurrence of a recurring task that was completed, from Todoist's
    activity log. The occurrence's date is the one the task had when it was
    completed, not the next one."""

    task_id: str
    completed_at: datetime
    due_datetime: datetime | None = None
    due_date: date | None = None
    """Like on a task, exactly one of the two is set."""


@dataclass(frozen=True)
class Event:
    """An event in the "Todoist" calendar.

    `id`, `etag` and `updated` are assigned by the calendar; an event that
    hasn't been inserted yet has them unset. An all-day event has dates as
    `start` and `end`, with `end` exclusive; a timed event has datetimes.
    """

    summary: str
    start: datetime | date
    end: datetime | date
    description: str = ""
    default_reminders: bool = True
    """Whether the calendar's default notifications apply. The sync never
    sets reminders of its own."""
    color_id: str | None = None
    """The calendar's color id; None is the calendar's own color."""
    todoist_id: str | None = None
    history_copy: bool = False
    """Marks a history copy, so it can be told apart from the live event."""
    id: str | None = None
    etag: str | None = None
    updated: datetime | None = None


@dataclass(frozen=True)
class HistoryCopy:
    """A history copy as last written: the task it belongs to, the occurrence
    it records (named by its start), and its event."""

    task_id: str
    occurrence: str
    event: Event
    title: str
    """The task's title when the occurrence was completed, without the
    completed prefix, so the copy can be repainted in another one."""
    completed_at: datetime
    """When the occurrence was completed, which decides whether the copy is
    still in the history window."""


@dataclass(frozen=True)
class TaskChanges:
    tasks: list[Task]
    sync_token: str
    timezone: str
    """The account's time zone as of this read, an IANA name: floating
    times in `tasks` are read in it."""
    removed_projects: frozenset[str] = frozenset()
    """Projects deleted or archived since the token. Todoist reports no
    change for their tasks."""


@dataclass(frozen=True)
class DeletedEvent:
    id: str
    deleted_at: datetime | None
    """When it was deleted, if the calendar says."""


@dataclass(frozen=True)
class EventChanges:
    events: list[Event]
    sync_token: str
    deleted: list[DeletedEvent] = field(default_factory=list[DeletedEvent])


@dataclass(frozen=True)
class SyncTokenExpired:
    """The calendar no longer accepts the sync token; a full listing is needed."""


@dataclass(frozen=True)
class Identity:
    """The calendar and the Todoist account a state store was built for."""

    calendar_id: str
    todoist_user_id: str


class CycleRefused(Exception):
    """The cycle stopped before acting on what it read, because going on
    could do lasting harm. The message says why and what to do; every cycle
    fails the same way until the operator acts."""
