"""The sync engine: one cycle of two-way sync between Todoist and the calendar."""

import logging
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from todoist_gcal_sync.config import Config
from todoist_gcal_sync.domain import DeletedEvent, Event, SyncTokenExpired, Task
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
    # Of the calendar changes, only deletions are acted on so far; the other
    # Calendar → Todoist rules don't exist yet.
    event_changes = calendar.list_changes(store.sync_token("calendar"))
    if isinstance(event_changes, SyncTokenExpired):
        # Reconciling a full listing against the mapping arrives with the
        # recovery rules; for now the listing only renews the token.
        event_changes = calendar.list_changes(None)
        assert not isinstance(event_changes, SyncTokenExpired)

    changed_tasks = {task.id: task for task in task_changes.tasks}
    undated, events_gone = _apply_event_deletions(event_changes.deleted, changed_tasks, todoist, store, config, clock)
    for task in task_changes.tasks:
        if task.id not in undated:
            _sync_task(task, calendar, store, config, event_gone=task.id in events_gone)

    if config.dry_run:
        # Leave tokens and snapshots alone so going live repeats this plan.
        return

    # Only advanced once every write above has succeeded, so a failed cycle
    # is retried in full. Our own writes come back in the next listing;
    # echo suppression against the stored snapshots arrives with the
    # Calendar → Todoist rules.
    store.set_sync_tokens(todoist=task_changes.sync_token, calendar=event_changes.sync_token)


def _apply_event_deletions(
    deletions: list[DeletedEvent],
    changed_tasks: dict[str, Task],
    todoist: TodoistPort,
    store: StateStore,
    config: Config,
    clock: Clock,
) -> tuple[set[str], set[str]]:
    """Remove the due date of each task whose event was deleted in the calendar.

    If the task changed in Todoist after the event was deleted, the later
    change wins: the task keeps its date and gets a new event. Returns the
    ids of the tasks made undated, and of all tasks whose event is gone.
    """
    undated: set[str] = set()
    events_gone: set[str] = set()
    for deletion in deletions:
        task_id = store.task_for_event(deletion.id)
        if task_id is None:
            # Our own delete coming back, or an event that was never mapped.
            continue
        events_gone.add(task_id)
        task = changed_tasks.get(task_id)
        # Google doesn't always say when an event was deleted; then it was
        # deleted at the latest now.
        deleted_at = deletion.deleted_at or clock()
        if task is not None and (task.is_deleted or (task.updated_at is not None and task.updated_at > deleted_at)):
            log.info("event %s was deleted, but task %s changed later and keeps its date", deletion.id, task_id)
            if not config.dry_run:
                store.forget_task(task_id)
            continue
        undated.add(task_id)
        if config.dry_run:
            log.info("dry run: would remove the due date of task %s, whose event %s was deleted", task_id, deletion.id)
            continue
        todoist.remove_due_date(task_id)
        store.forget_task(task_id)
    return undated, events_gone


def _sync_task(
    task: Task, calendar: CalendarPort, store: StateStore, config: Config, event_gone: bool = False
) -> None:
    """Make the task's event match the task: insert, patch or delete it.

    Each write is recorded as soon as the calendar confirms it, so a retry
    after a failed cycle compares against what was really written and
    neither repeats nor duplicates it. `event_gone` means the mapped event
    was deleted in the calendar, so a dated task needs a new one.
    """
    synced = None if event_gone else store.synced_event(task.id)
    # Check `is_deleted` first: a tombstone's other fields are blanked out.
    if task.is_deleted or (task.due_datetime is None and task.due_date is None):
        if synced is None:
            return
        assert synced.id is not None
        if config.dry_run:
            log.info("dry run: would delete event %s (%r) for task %s", synced.id, synced.summary, task.id)
            return
        calendar.delete_event(synced.id)
        store.forget_task(task.id)
        return

    event = _event_for(task, config)
    if synced is None:
        if config.dry_run:
            log.info("dry run: would insert event %r at %s for task %s", event.summary, event.start, task.id)
            return
        store.record_synced(task, calendar.insert_event(event))
    elif _differs(event, synced):
        event = replace(event, id=synced.id)
        if config.dry_run:
            log.info(
                "dry run: would patch event %s to %r at %s for task %s", synced.id, event.summary, event.start, task.id
            )
            return
        store.record_synced(task, calendar.patch_event(event))


def _event_for(task: Task, config: Config) -> Event:
    if task.due_datetime is None:
        assert task.due_date is not None
        return Event(
            summary=task.content,
            start=task.due_date,
            end=task.due_date + timedelta(days=1),
            todoist_id=task.id,
        )
    duration = timedelta(minutes=task.duration_minutes or config.default_duration_minutes)
    # In UTC, because adding to a zoned datetime adds wall-clock time (off by
    # an hour across a daylight-saving change), and because Python never
    # finds an ambiguous zoned time equal to a time in another zone, which
    # would make every cycle patch the event again.
    start = task.due_datetime.astimezone(UTC)
    return Event(
        summary=task.content,
        start=start,
        end=start + duration,
        todoist_id=task.id,
    )


def _differs(wanted: Event, synced: Event) -> bool:
    """Whether the synced event needs a patch to look like `wanted`."""
    return (wanted.summary, wanted.start, wanted.end) != (synced.summary, synced.start, synced.end)
