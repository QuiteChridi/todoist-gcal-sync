"""Calendar → Todoist: what the task becomes when the user edits its event."""

from dataclasses import replace
from datetime import date, datetime

from todoist_gcal_sync.config import Config
from todoist_gcal_sync.domain import Event, Task
from todoist_gcal_sync.event_content import COMPLETED_PREFIX


def task_after_edit(task: Task, listed: Event, synced: Event, config: Config) -> Task | None:
    """The task as the user's edits to its event make it, or None if they
    left the title, time and length as synced.

    `task` and `synced` are the snapshots of the last write.
    """
    after = task
    if listed.summary != synced.summary:
        after = replace(after, content=listed.summary.removeprefix(COMPLETED_PREFIX))
    if (listed.start, listed.end) != (synced.start, synced.end):
        after = _rescheduled(after, listed, config)
    return None if after == task else after


def new_task_for(event: Event, config: Config) -> Task:
    """The task for an event the user created, which has none yet. Its id is
    assigned by Todoist."""
    content = event.summary.removeprefix(COMPLETED_PREFIX) or "(No title)"
    task = _rescheduled(Task(id="", content=content), event, config)
    if task.due_datetime is not None:
        assert isinstance(event.end, datetime) and isinstance(event.start, datetime)
        minutes = int((event.end - event.start).total_seconds() // 60)
        # Todoist has no zero-length tasks.
        task = replace(task, duration_minutes=minutes if minutes > 0 else None)
    return task


def _rescheduled(task: Task, listed: Event, config: Config) -> Task:
    if not isinstance(listed.start, datetime):
        assert isinstance(listed.start, date)
        # All-day: the duration means nothing, and is kept for a switch back.
        return replace(task, due_date=listed.start, due_datetime=None)
    assert isinstance(listed.end, datetime)
    minutes = int((listed.end - listed.start).total_seconds() // 60)
    if task.duration_minutes is None and minutes == config.default_duration_minutes:
        duration = None
    else:
        duration = minutes
    return replace(task, due_datetime=listed.start, due_date=None, duration_minutes=duration)
