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
