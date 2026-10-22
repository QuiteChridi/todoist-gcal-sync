"""The sync engine: one cycle of two-way sync between Todoist and the calendar.

A cycle reads both sides' changes, joins them through the mapping into one
sync item per task, then reconciles each sync item on its own and applies
the outcome before moving on to the next.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

from todoist_gcal_sync.config import Config
from todoist_gcal_sync.domain import DeletedEvent, Event, EventChanges, SyncTokenExpired, Task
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
    event_changes = calendar.list_changes(store.sync_token("calendar"))
    if isinstance(event_changes, SyncTokenExpired):
        # Reconciling a full listing against the mapping arrives with the
        # recovery rules; for now the listing only renews the token.
        event_changes = calendar.list_changes(None)
        assert not isinstance(event_changes, SyncTokenExpired)

    sync_items = _join(task_changes.tasks, event_changes, store, listing_complete=False)
    context = Context(now=clock(), config=config)
    for sync_item in sync_items:
        _apply(_reconcile(sync_item, context), todoist, calendar, store, config.dry_run)

    if config.dry_run:
        # Leave tokens and snapshots alone so going live repeats this plan.
        return

    # Only advanced once every write above has succeeded, so a failed cycle
    # is retried in full. Our own writes come back in the next listing;
    # echo suppression against the stored snapshots arrives with the
    # Calendar → Todoist rules.
    store.set_sync_tokens(todoist=task_changes.sync_token, calendar=event_changes.sync_token)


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


@dataclass(frozen=True)
class InsertEvent:
    task: Task
    event: Event


@dataclass(frozen=True)
class PatchEvent:
    task: Task
    event: Event


@dataclass(frozen=True)
class DeleteEvent:
    task_id: str
    event: Event


@dataclass(frozen=True)
class RemoveDueDate:
    task_id: str
    event_id: str


@dataclass(frozen=True)
class ForgetMapping:
    task_id: str


type Step = InsertEvent | PatchEvent | DeleteEvent | RemoveDueDate | ForgetMapping


def _reconcile(sync_item: SyncItem, context: Context) -> list[Step]:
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
            return [RemoveDueDate(sync_item.task_id, event.id)]
        # The later change wins: the task keeps its date and gets a new event.
        log.info("event %s was deleted, but task %s changed later and keeps its date", event.id, task.id)
        return [ForgetMapping(task.id), *_follow_task(task, None, context.config)]
    if task is None:
        # The Calendar → Todoist rules for changed events don't exist yet.
        return []
    return _follow_task(task, sync_item.event_snapshot, context.config)


def _follow_task(task: Task, event_snapshot: Event | None, config: Config) -> list[Step]:
    """Make the task's event match the task: insert, patch or delete it.

    `event_snapshot` is the task's event as last written, or None if it has none.
    """
    # Check `is_deleted` first: a tombstone's other fields are blanked out.
    if task.is_deleted or (task.due_datetime is None and task.due_date is None):
        return [] if event_snapshot is None else [DeleteEvent(task.id, event_snapshot)]
    event = _event_for(task, config)
    if event_snapshot is None:
        return [InsertEvent(task, event)]
    if _differs(event, event_snapshot):
        return [PatchEvent(task, replace(event, id=event_snapshot.id))]
    return []


def _apply(
    steps: list[Step], todoist: TodoistPort, calendar: CalendarPort, store: StateStore, dry_run: bool
) -> None:
    """Carry out a sync item's writes, or only log them in a dry run.

    Each write is recorded as soon as its side confirms it, so a retry
    after a failed cycle compares against what was really written and
    neither repeats nor duplicates it.
    """
    for step in steps:
        match step:
            case InsertEvent(task, event):
                if dry_run:
                    log.info("dry run: would insert event %r at %s for task %s", event.summary, event.start, task.id)
                    continue
                store.record_synced(task, calendar.insert_event(event))
            case PatchEvent(task, event):
                if dry_run:
                    log.info(
                        "dry run: would patch event %s to %r at %s for task %s",
                        event.id,
                        event.summary,
                        event.start,
                        task.id,
                    )
                    continue
                store.record_synced(task, calendar.patch_event(event))
            case DeleteEvent(task_id, event):
                assert event.id is not None
                if dry_run:
                    log.info("dry run: would delete event %s (%r) for task %s", event.id, event.summary, task_id)
                    continue
                calendar.delete_event(event.id)
                store.forget_task(task_id)
            case RemoveDueDate(task_id, event_id):
                if dry_run:
                    log.info(
                        "dry run: would remove the due date of task %s, whose event %s was deleted", task_id, event_id
                    )
                    continue
                todoist.remove_due_date(task_id)
                store.forget_task(task_id)
            case ForgetMapping(task_id):
                if not dry_run:
                    store.forget_task(task_id)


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
