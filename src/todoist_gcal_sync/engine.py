"""The sync engine: one cycle of two-way sync between Todoist and the calendar.

A cycle reads both sides' changes, joins them through the mapping into one
sync item per task, then reconciles each sync item on its own into intents
and hands them to the write module before moving on to the next. The rules
never write and never know whether the cycle is a dry run.
"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

from todoist_gcal_sync.config import Config
from todoist_gcal_sync.domain import DeletedEvent, Event, EventChanges, SyncTokenExpired, Task
from todoist_gcal_sync.ports import CalendarPort, TodoistPort
from todoist_gcal_sync.state import StateStore
from todoist_gcal_sync.writes import (
    DeleteEventForTask,
    InsertEventForTask,
    Intent,
    KeepDateAfterEventDeleted,
    PatchEventForTask,
    RemoveDueDateForDeletedEvent,
    writes_for,
)

Clock = Callable[[], datetime]


def run_cycle(
    todoist: TodoistPort,
    calendar: CalendarPort,
    store: StateStore,
    config: Config,
    clock: Clock,
) -> None:
    task_changes = todoist.fetch_changes(store.sync_token("todoist"))
    event_changes = calendar.list_changes(store.sync_token("calendar"))
    if isinstance(event_changes, SyncTokenExpired):
        # Reconciling a full listing against the mapping arrives with the
        # recovery rules; for now the listing only renews the token.
        event_changes = calendar.list_changes(None)
        assert not isinstance(event_changes, SyncTokenExpired)

    sync_items = _join(task_changes.tasks, event_changes, store, listing_complete=False)
    context = Context(now=clock(), config=config)
    writes = writes_for(config, todoist, calendar, store)
    for sync_item in sync_items:
        for intent in _reconcile(sync_item, context):
            writes.perform(intent)
    # Only reached once every write above has succeeded, so a failed cycle
    # is retried in full.
    writes.commit(todoist_token=task_changes.sync_token, calendar_token=event_changes.sync_token)


@dataclass(frozen=True)
class SyncItem:
    """One task and its live event: what changed on each side this cycle, and
    the snapshots of the last confirmed write.

    A missing change means unchanged this cycle, not gone: a deleted task is
    a tombstone, and a deleted event a `DeletedEvent`.
    """

    task_id: str
    task: Task | None
    task_snapshot: Task | None
    event: Event | DeletedEvent | None
    event_snapshot: Event | None
    """None when the task has no mapped event."""


@dataclass(frozen=True)
class Context:
    """Facts that span sync items, fixed for the cycle before any is reconciled."""

    now: datetime
    config: Config


def _join(
    tasks: list[Task], event_changes: EventChanges, store: StateStore, listing_complete: bool
) -> list[SyncItem]:
    """Pair each changed task and each changed event with its counterpart
    through the mapping, and read their snapshots.

    After a complete listing, a mapped event that isn't listed was deleted.
    """
    task_for_event = {event_id: task_id for task_id, event_id in store.mappings().items()}
    event_side: list[Event | DeletedEvent] = [*event_changes.events, *event_changes.deleted]
    if listing_complete:
        reported = {change.id for change in event_side}
        event_side += [
            DeletedEvent(event_id, deleted_at=None) for event_id in task_for_event if event_id not in reported
        ]

    changed_events: dict[str, Event | DeletedEvent] = {}
    for change in event_side:
        task_id = None if change.id is None else task_for_event.get(change.id)
        # Unmapped: the echo of our own delete, or an event created in the
        # calendar, which no rule acts on yet.
        if task_id is not None:
            changed_events[task_id] = change

    changed_tasks = {task.id: task for task in tasks}
    return [
        SyncItem(
            task_id=task_id,
            task=changed_tasks.get(task_id),
            task_snapshot=store.synced_task(task_id),
            event=changed_events.get(task_id),
            event_snapshot=store.synced_event(task_id),
        )
        # Event-side changes first, as the old deletion pass ran first. Only
        # the order of writes within a failed cycle depends on it.
        for task_id in dict.fromkeys([*changed_events, *changed_tasks])
    ]


def _reconcile(sync_item: SyncItem, context: Context) -> list[Intent]:
    """Decide the writes that bring the sync item's two sides together."""
    task, event = sync_item.task, sync_item.event
    if isinstance(event, DeletedEvent):
        # Google doesn't always say when an event was deleted; then it was
        # deleted at the latest now.
        deleted_at = event.deleted_at or context.now
        changed_later = task is not None and (
            task.is_deleted or (task.updated_at is not None and task.updated_at > deleted_at)
        )
        if task is None or not changed_later:
            return [RemoveDueDateForDeletedEvent(sync_item.task_id, event.id)]
        # The later change wins: the task keeps its date and gets a new event.
        return [KeepDateAfterEventDeleted(task.id, event.id), *_follow_task(task, None, context.config)]
    if task is None:
        # The Calendar → Todoist rules for changed events don't exist yet.
        return []
    return _follow_task(task, sync_item.event_snapshot, context.config)


def _follow_task(task: Task, event_snapshot: Event | None, config: Config) -> list[Intent]:
    """Make the task's event match the task: insert, patch or delete it.

    `event_snapshot` is the task's event as last written, or None if it has none.
    """
    # Check `is_deleted` first: a tombstone's other fields are blanked out.
    if task.is_deleted or (task.due_datetime is None and task.due_date is None):
        return [] if event_snapshot is None else [DeleteEventForTask(task.id, event_snapshot)]
    event = _event_for(task, config)
    if event_snapshot is None:
        return [InsertEventForTask(task, event)]
    if _differs(event, event_snapshot):
        return [PatchEventForTask(task, replace(event, id=event_snapshot.id))]
    return []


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
