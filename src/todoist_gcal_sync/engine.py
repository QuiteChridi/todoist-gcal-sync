"""The sync engine: one cycle of two-way sync between Todoist and the calendar."""

import logging
from collections.abc import Callable
from datetime import datetime, timedelta

from todoist_gcal_sync.config import Config
from todoist_gcal_sync.domain import Event, SyncTokenExpired, Task
from todoist_gcal_sync.ports import CalendarPort, TodoistPort
from todoist_gcal_sync.state import StateStore

Clock = Callable[[], datetime]

log = logging.getLogger(__name__)


def run_cycle(
    todoist: TodoistPort,
    calendar: CalendarPort,
    store: StateStore,
    config: Config,
    clock: Clock,
) -> None:
    task_changes = todoist.fetch_changes(store.sync_token("todoist"))
    # Calendar changes are only fetched to keep the token current; the
    # Calendar → Todoist rules don't exist yet.
    event_changes = calendar.list_changes(store.sync_token("calendar"))
    if isinstance(event_changes, SyncTokenExpired):
        # Reconciling a full listing against the mapping arrives with the
        # recovery rules; for now the listing only renews the token.
        event_changes = calendar.list_changes(None)
        assert not isinstance(event_changes, SyncTokenExpired)

    for task in task_changes.tasks:
        if task.due_datetime is None:
            continue
        if store.event_id_for_task(task.id) is not None:
            # Already has an event (e.g. a retry after a failed cycle).
            # Updating it arrives with the open-task lifecycle.
            continue
        event = _event_for(task, config)
        if config.dry_run:
            log.info("dry run: would insert event %r at %s for task %s", event.summary, event.start, task.id)
            continue
        inserted = calendar.insert_event(event)
        store.record_synced(task, inserted)

    if config.dry_run:
        # Leave tokens and snapshots alone so going live repeats this plan.
        return

    # Only advanced once every write above has succeeded, so a failed cycle
    # is retried in full. Our own inserts come back in the next listing;
    # echo suppression against the stored snapshots arrives with the
    # Calendar → Todoist rules.
    store.set_sync_tokens(todoist=task_changes.sync_token, calendar=event_changes.sync_token)


def _event_for(task: Task, config: Config) -> Event:
    assert task.due_datetime is not None
    duration = task.duration_minutes or config.default_duration_minutes
    return Event(
        summary=task.content,
        start=task.due_datetime,
        end=task.due_datetime + timedelta(minutes=duration),
        todoist_id=task.id,
    )
