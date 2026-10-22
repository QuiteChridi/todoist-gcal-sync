"""What a task's live event looks like: its synced content built from the
task, and whether a stored event needs a patch to match it.

A field added to `Event` is compared here without further code, and saved
and read back by the snapshot without further code; it only needs a value
in `event_for` and a translation in the calendar adapter.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from datetime import UTC, date, datetime, timedelta
from typing import Any

from todoist_gcal_sync.config import Config
from todoist_gcal_sync.domain import Event, Task

COMPLETED_PREFIX = "✓ "
COMPLETED_COLOR_ID = "10"
"""The completed color: Basil, the green of completed tasks."""

_ASSIGNED_BY_CALENDAR = frozenset({"id", "etag", "updated"})
_GENERATED = frozenset({"description", "default_reminders"})
"""Fields written one way from the task. Calendar edits to them are never
read back; they are overwritten on the next cycle."""


@dataclass(frozen=True)
class Names:
    """The names a task refers to by id, for its event's description."""

    projects: Mapping[str, str] = field(default_factory=dict[str, str])
    tasks: Mapping[str, str] = field(default_factory=dict[str, str])
    """Task titles; holds at least the parents of the cycle's changed tasks."""


def event_for(task: Task, config: Config, names: Names) -> Event:
    """The event a dated task should have."""
    start: datetime | date
    end: datetime | date
    if task.due_datetime is None:
        assert task.due_date is not None
        start, end = task.due_date, task.due_date + timedelta(days=1)
    else:
        # In UTC, because adding to a zoned datetime adds wall-clock time (off
        # by an hour across a daylight-saving change), and because Python
        # never finds an ambiguous zoned time equal to a time in another zone,
        # which would make every cycle patch the event again.
        start = task.due_datetime.astimezone(UTC)
        end = start + timedelta(minutes=task.duration_minutes or config.default_duration_minutes)
    return Event(
        summary=f"{COMPLETED_PREFIX}{task.content}" if task.checked else task.content,
        start=start,
        end=end,
        description=_description(task, names),
        default_reminders=False,
        color_id=COMPLETED_COLOR_ID if task.checked else None,
        todoist_id=task.id,
    )


def _description(task: Task, names: Names) -> str:
    lines: list[str] = []
    if (project := names.projects.get(task.project_id or "")) is not None:
        lines.append(f"Project: {project}")
    if task.labels:
        lines.append("Labels: " + ", ".join(f"@{label}" for label in task.labels))
    if task.parent_id is not None and (parent := names.tasks.get(task.parent_id)) is not None:
        lines.append(f"Parent: {parent}")
    lines.append(f"https://app.todoist.com/app/task/{task.id}")
    return "\n\n".join([task.description, "\n".join(lines)] if task.description else ["\n".join(lines)])


def needs_patch(wanted: Event, synced: Event) -> bool:
    """Whether the synced event needs a patch to look like `wanted`."""
    return _content(wanted) != _content(synced)


def generated_edited(listed: Event, synced: Event) -> bool:
    """Whether the event as the calendar lists it has edits, since it was
    synced, to the fields the sync generates one way."""
    return _generated(listed) != _generated(synced)


def only_generated_edited(listed: Event, synced: Event) -> bool:
    """Whether the generated fields are the only edits to the synced event."""
    return generated_edited(listed, synced) and _two_way(listed) == _two_way(synced)


def _content(event: Event) -> dict[str, Any]:
    return {f.name: getattr(event, f.name) for f in fields(event) if f.name not in _ASSIGNED_BY_CALENDAR}


def _generated(event: Event) -> dict[str, Any]:
    return {name: value for name, value in _content(event).items() if name in _GENERATED}


def _two_way(event: Event) -> dict[str, Any]:
    return {name: value for name, value in _content(event).items() if name not in _GENERATED}
