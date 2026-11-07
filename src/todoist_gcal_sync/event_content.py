"""Both directions of a task's content on the calendar: what a task's event
shows, and what a task becomes from its event.

Todoist → calendar, every event the sync writes is built here in full: a
task's live event (completed or not, as the task's checked state decides)
and the history copy of a completed occurrence. Calendar → Todoist, an edit
to an event or an event the user created is read back as a task. Only this
module knows how an event shows the completed color and prefix.

A field added to `Event` is compared here without further code, and saved
and read back by the snapshot without further code; it only needs a value
in `live_event` and a translation in the calendar adapter.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field, fields, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

from todoist_gcal_sync.config import Config
from todoist_gcal_sync.domain import Event, HistoryCopy, RecurringCompletion, Task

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


@dataclass(frozen=True)
class EventContent:
    """The content rules of one cycle, built from the config and the cycle's
    names."""

    config: Config
    names: Names

    def live_event(self, task: Task, id: str | None = None) -> Event:
        """The live event a dated task should have; `id` is its stored
        event's, to patch that one."""
        start: datetime | date
        end: datetime | date
        if task.due_datetime is None:
            assert task.due_date is not None
            start, end = task.due_date, task.due_date + timedelta(days=1)
        else:
            # In UTC, because adding to a zoned datetime adds wall-clock time
            # (off by an hour across a daylight-saving change), and because
            # Python never finds an ambiguous zoned time equal to a time in
            # another zone, which would make every cycle patch the event again.
            start = task.due_datetime.astimezone(UTC)
            end = start + timedelta(
                minutes=task.duration_minutes or self.config.default_duration_minutes
            )
        return Event(
            summary=self._completed_title(task.content) if task.checked else task.content,
            start=start,
            end=end,
            description=self._description(task),
            # A reminder for a task that is done would only nag.
            default_reminders=self.config.event_reminders == "default" and not task.checked,
            color_id=self.config.completed_color if task.checked else None,
            todoist_id=task.id,
            id=id,
        )

    def history_copy(self, task: Task, completion: RecurringCompletion) -> HistoryCopy:
        """The history copy of the recurring task's completed occurrence."""
        done = replace(
            task,
            due_datetime=completion.due_datetime,
            due_date=completion.due_date,
            checked=True,
            completed_at=completion.completed_at,
        )
        event = replace(self.live_event(done), history_copy=True)
        return HistoryCopy(
            task.id, event.start.isoformat(), event, task.content, completion.completed_at
        )

    def repainted_history_copy(self, copy: HistoryCopy) -> Event:
        """The history copy in the current completed color and prefix. It
        keeps its recorded title and occurrence: it is a fixed record, never
        rebuilt from the task as it is now."""
        return replace(
            copy.event,
            summary=self._completed_title(copy.title),
            color_id=self.config.completed_color,
        )

    def task_after_edit(self, task: Task, listed: Event, synced: Event) -> Task | None:
        """The task as the user's edits to its event make it, or None if they
        left the title, time and length as synced.

        `task` and `synced` are the snapshots of the last write.
        """
        after = task
        if listed.summary != synced.summary:
            after = replace(after, content=self._plain_title(listed.summary))
        if (listed.start, listed.end) != (synced.start, synced.end):
            after = self._rescheduled(after, listed)
        return None if after == task else after

    def task_for_created_event(self, event: Event) -> Task:
        """The task for an event the user created, which has none yet. Its id
        is assigned by Todoist."""
        content = self._plain_title(event.summary) or "(No title)"
        task = self._rescheduled(Task(id="", content=content), event)
        if task.due_datetime is not None:
            # Todoist has no zero-length tasks.
            minutes = _minutes(event)
            task = replace(task, duration_minutes=minutes if minutes > 0 else None)
        return task

    def shows_completed(self, event: Event) -> bool:
        """Whether the event as listed has the completed color."""
        return event.color_id == self.config.completed_color

    def lost_completed_color(self, listed: Event, synced: Event) -> bool:
        """Whether the user took the completed color off the completed event
        that was synced. A color the sync wrote itself is no such signal,
        so an event in an earlier completed color is only repainted."""
        return not self.shows_completed(listed) and listed.color_id != synced.color_id

    def needs_patch(self, wanted: Event, synced: Event) -> bool:
        """Whether the synced event needs a patch to look like `wanted`."""
        return _content(wanted) != _content(synced)

    def generated_edited(self, listed: Event, synced: Event) -> bool:
        """Whether the event as the calendar lists it has edits, since it was
        synced, to the fields the sync generates one way."""
        return _generated(listed) != _generated(synced)

    def only_generated_edited(self, listed: Event, synced: Event) -> bool:
        """Whether the generated fields are the only edits to the synced event."""
        return self.generated_edited(listed, synced) and _two_way(listed) == _two_way(synced)

    def _completed_title(self, title: str) -> str:
        prefix = self.config.completed_prefix
        return f"{prefix} {title}" if prefix else title

    def _plain_title(self, summary: str) -> str:
        return _plain_title(self.config, summary)

    def _description(self, task: Task) -> str:
        lines: list[str] = []
        if (project := self.names.projects.get(task.project_id or "")) is not None:
            lines.append(f"Project: {project}")
        if task.labels:
            lines.append("Labels: " + ", ".join(f"@{label}" for label in task.labels))
        if (
            task.parent_id is not None
            and (parent := self.names.tasks.get(task.parent_id)) is not None
        ):
            lines.append(f"Parent: {parent}")
        lines.append(f"https://app.todoist.com/app/task/{task.id}")
        return "\n\n".join(
            [task.description, "\n".join(lines)] if task.description else ["\n".join(lines)]
        )

    def _rescheduled(self, task: Task, listed: Event) -> Task:
        if not isinstance(listed.start, datetime):
            assert isinstance(listed.start, date)
            # All-day: the duration means nothing, and is kept for a switch back.
            return replace(task, due_date=listed.start, due_datetime=None)
        minutes = _minutes(listed)
        # A task without a length shows the default one, and keeps none.
        if task.duration_minutes is None and minutes == self.config.default_duration_minutes:
            duration = None
        else:
            duration = minutes
        return replace(task, due_datetime=listed.start, due_date=None, duration_minutes=duration)


def adopted_history_copy(config: Config, event: Event, completed_at: datetime) -> HistoryCopy:
    """A listed history copy that the state store doesn't know. It records
    the title it shows; occurrences are named by their start in UTC, as the
    copies are written."""
    assert event.todoist_id is not None
    start = event.start.astimezone(UTC) if isinstance(event.start, datetime) else event.start
    return HistoryCopy(
        event.todoist_id,
        start.isoformat(),
        event,
        _plain_title(config, event.summary),
        completed_at,
    )


def _plain_title(config: Config, summary: str) -> str:
    """The title without a leading completed prefix and the whitespace after
    it, as when the user typed the prefix."""
    prefix = config.completed_prefix
    return (
        summary.removeprefix(prefix).lstrip() if prefix and summary.startswith(prefix) else summary
    )


def _minutes(event: Event) -> int:
    assert isinstance(event.start, datetime) and isinstance(event.end, datetime)
    return int((event.end - event.start).total_seconds() // 60)


def _content(event: Event) -> dict[str, Any]:
    return {
        f.name: getattr(event, f.name) for f in fields(event) if f.name not in _ASSIGNED_BY_CALENDAR
    }


def _generated(event: Event) -> dict[str, Any]:
    return {name: value for name, value in _content(event).items() if name in _GENERATED}


def _two_way(event: Event) -> dict[str, Any]:
    return {name: value for name, value in _content(event).items() if name not in _GENERATED}
