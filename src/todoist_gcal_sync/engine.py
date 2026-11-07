"""The sync engine: one cycle of two-way sync between Todoist and the calendar.

A cycle reads both sides' changes and the state store once, through the read
module, as one sync item per task and per event the user created. It then
reconciles each sync item on its own into intents and hands them to the
write module before moving on to the next. The rules never read or write,
and never know whether the cycle is a dry run.
"""

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta

from todoist_gcal_sync.config import Config
from todoist_gcal_sync.domain import DeletedEvent, Event, RecurringCompletion, Task
from todoist_gcal_sync.calendar_edits import new_task_for, task_after_edit
from todoist_gcal_sync.event_content import (
    COMPLETED_COLOR_ID,
    COMPLETED_PREFIX,
    Names,
    event_for,
    generated_edited,
    needs_patch,
    only_generated_edited,
)
from todoist_gcal_sync.ports import CalendarPort, TodoistPort
from todoist_gcal_sync.reads import Context, SyncItem, completed_an_occurrence, observe
from todoist_gcal_sync.scope import in_scope
from todoist_gcal_sync.state import StateStore
from todoist_gcal_sync.writes import (
    AdoptEvent,
    AdoptHistoryCopy,
    CompleteTaskFromEvent,
    CreateTaskForEvent,
    DeleteEventForTask,
    InsertEventForTask,
    InsertHistoryCopy,
    Intent,
    KeepDateAfterEventDeleted,
    PatchEventForTask,
    RemoveDueDateForDeletedEvent,
    ReopenTaskFromEvent,
    RestoreHistoryCopy,
    UpdateTaskFromEvent,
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
    observation = observe(todoist, calendar, store, config, clock())
    writes = writes_for(config, todoist, calendar, store)
    for sync_item in observation.sync_items:
        for intent in _reconcile(sync_item, observation.context):
            writes.perform(intent)
    # Only reached once every write above has succeeded, so a failed cycle
    # is retried in full.
    commit = observation.commit
    writes.commit(
        todoist_token=commit.todoist_token,
        calendar_token=commit.calendar_token,
        rules_fingerprint=commit.rules_fingerprint,
    )


def _reconcile(sync_item: SyncItem, context: Context) -> list[Intent]:
    """Decide the writes that bring the sync item's sides together. Adoptions
    come first, so the store knows the adopted events before the other writes."""
    return [*_adoptions(sync_item), *_restored_history_copies(sync_item), *_rules(sync_item, context)]


def _adoptions(sync_item: SyncItem) -> list[Intent]:
    intents: list[Intent] = []
    if sync_item.adopted:
        assert sync_item.task_snapshot is not None and sync_item.event_snapshot is not None
        intents.append(AdoptEvent(sync_item.task_snapshot, sync_item.event_snapshot))
    return [*intents, *(AdoptHistoryCopy(copy) for copy in sync_item.adopted_copies)]


def _restored_history_copies(sync_item: SyncItem) -> list[Intent]:
    """History copies are never edited: restore each one the user changed."""
    return [
        RestoreHistoryCopy(listed.copy.task_id, listed.copy.occurrence, listed.copy.event)
        for listed in sync_item.history_copies
        if listed.edit is not None and needs_patch(listed.copy.event, listed.edit)
    ]


def _task_for_created_event(event: Event, context: Context) -> list[Intent]:
    """The user created the event: it gets an Inbox task, unless it is older
    than the history window."""
    cutoff = context.now - timedelta(days=context.config.history_window_days)
    if event.start < cutoff if isinstance(event.start, datetime) else event.start < cutoff.date():
        return []
    config, names = context.config, context.names
    return [CreateTaskForEvent(new_task_for(event, config), event, lambda task: event_for(task, config, names))]


def _rules(sync_item: SyncItem, context: Context) -> list[Intent]:
    task, event = sync_item.task, sync_item.event
    if sync_item.task_id is None:
        assert isinstance(event, Event)
        return _task_for_created_event(event, context)
    if task is None and event is None:
        # Only its history copies changed.
        return []
    if _completed_before_history_window(sync_item, context):
        return []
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
        return [KeepDateAfterEventDeleted(task.id, event.id), *_follow_task(task, None, context)]
    snapshot = sync_item.event_snapshot
    if task is None:
        # A changed event reaches a sync item through its mapping, which is
        # recorded together with both snapshots.
        assert isinstance(event, Event)
        assert snapshot is not None
        assert sync_item.task_snapshot is not None
        return _follow_event(sync_item.task_snapshot, sync_item.task_snapshot, event, snapshot, Names(), context)
    if _calendar_wins(sync_item, context):
        assert isinstance(event, Event)
        assert snapshot is not None
        assert sync_item.task_snapshot is not None
        return [
            *_history_copies(sync_item, task, context),
            *_follow_event(task, sync_item.task_snapshot, event, snapshot, context.names, context, conflict=True),
        ]
    return [
        *_history_copies(sync_item, task, context),
        *_follow_task(task, snapshot, context, event),
    ]


def _calendar_wins(sync_item: SyncItem, context: Context) -> bool:
    """Whether the task and its event both changed and the event changed
    later, so the user's edit to the event beats the task's change.

    Only edits the sync reads back count: an edit to a generated field is
    overwritten whatever its time. A deleted or no longer synced task has no
    event to edit."""
    task, event, snapshot = sync_item.task, sync_item.event, sync_item.event_snapshot
    task_snapshot = sync_item.task_snapshot
    if (
        task is None
        or not isinstance(event, Event)
        or snapshot is None
        or task_snapshot is None
        or not _wants_event(task, context)
        or task.updated_at is None
        or event.updated is None
        or event.updated <= task.updated_at
        # A task that equals its snapshot besides its time is our own write.
        or replace(task, updated_at=None) == replace(task_snapshot, updated_at=None)
    ):
        return False
    if task_snapshot.checked:
        return event.color_id != COMPLETED_COLOR_ID
    return event.color_id == COMPLETED_COLOR_ID or task_after_edit(task_snapshot, event, snapshot, context.config) is not None


def _follow_event(
    task: Task,
    task_snapshot: Task,
    event: Event,
    snapshot: Event,
    names: Names,
    context: Context,
    conflict: bool = False,
) -> list[Intent]:
    """Make the task match the user's edits to its event.

    `task` is the task as it is now, `task_snapshot` as last synced; they
    differ when the task changed too and the event's edit wins."""
    if task_snapshot.checked:
        return _locked_event(task, event, snapshot, (context.config, names) if conflict else None)
    after = task_after_edit(task, event, snapshot, context.config)
    if event.color_id == COMPLETED_COLOR_ID:
        target = after or task
        new = event_for(target, context.config, Names())
        wanted = replace(
            snapshot,
            summary=f"{COMPLETED_PREFIX}{new.summary}",
            start=new.start,
            end=new.end,
            color_id=COMPLETED_COLOR_ID,
        )
        return [CompleteTaskFromEvent(task, target, wanted)]
    if after is None:
        if conflict:
            # The edit leaves the task as it is now: only the event follows.
            return _follow_task(task, snapshot, context, event)
        if only_generated_edited(event, snapshot):
            return [PatchEventForTask(task, snapshot)]
        return []
    # The event keeps what it generates, and shows the task's new title. Names
    # are only known for changed tasks, so an unchanged one starts from the snapshot.
    new = event_for(after, context.config, names)
    if conflict:
        wanted = replace(new, id=snapshot.id)
    else:
        wanted = replace(snapshot, summary=new.summary, start=new.start, end=new.end)
    intents: list[Intent] = [UpdateTaskFromEvent(task, after, event)]
    if needs_patch(wanted, event):
        intents.append(PatchEventForTask(after, wanted))
    return intents


def _locked_event(
    task_snapshot: Task, event: Event, snapshot: Event, changed: tuple[Config, Names] | None = None
) -> list[Intent]:
    """A completed task's event takes no edits but its color: taking the
    completed color off reopens the task, and anything else is overwritten.

    `changed` is the config and names to build the reopened event from when
    the task changed too, so the event shows the task as it is now."""
    if event.color_id != COMPLETED_COLOR_ID:
        if changed is None:
            wanted = replace(snapshot, summary=snapshot.summary.removeprefix(COMPLETED_PREFIX), color_id=None)
        else:
            reopened = replace(task_snapshot, checked=False, completed_at=None)
            wanted = replace(event_for(reopened, *changed), id=snapshot.id)
        return [ReopenTaskFromEvent(task_snapshot, wanted)]
    if needs_patch(snapshot, event):
        return [PatchEventForTask(task_snapshot, snapshot)]
    return []


def _history_copies(sync_item: SyncItem, task: Task, context: Context) -> list[Intent]:
    """A history copy for each occurrence of the recurring task that was
    completed and has none yet, so no signal leaves a duplicate.

    The activity log names the completed occurrences. If it doesn't have the
    completion (yet), the occurrence is the due date the task had at its last
    sync."""
    snapshot = sync_item.task_snapshot
    if snapshot is None or not completed_an_occurrence(task, snapshot) or not _wants_event(task, context):
        return []
    completions = list(sync_item.completions)
    if not completions:
        completions = [
            RecurringCompletion(
                task.id,
                completed_at=task.updated_at or context.now,
                due_datetime=snapshot.due_datetime,
                due_date=snapshot.due_date,
            )
        ]
    cutoff = context.now - timedelta(days=context.config.history_window_days)
    known = set(sync_item.history_occurrences)
    intents: list[Intent] = []
    for completion in sorted(completions, key=lambda c: c.completed_at):
        if completion.completed_at < cutoff:
            continue
        done = replace(
            task,
            due_datetime=completion.due_datetime,
            due_date=completion.due_date,
            checked=True,
            completed_at=completion.completed_at,
        )
        copy = replace(event_for(done, context.config, context.names), history_copy=True)
        occurrence = copy.start.isoformat()
        if occurrence not in known:
            known.add(occurrence)
            intents.append(InsertHistoryCopy(task.id, occurrence, copy))
    return intents


def _completed_before_history_window(sync_item: SyncItem, context: Context) -> bool:
    """Whether the task was completed longer ago than the history window.
    Its event is history that is no longer synced, whatever changes.

    A deleted task is a tombstone with nothing to tell, so its snapshot
    says."""
    task = sync_item.task
    if task is None or task.is_deleted:
        task = sync_item.task_snapshot
    cutoff = context.now - timedelta(days=context.config.history_window_days)
    return task is not None and task.checked and task.completed_at is not None and task.completed_at < cutoff


def _wants_event(task: Task, context: Context) -> bool:
    """Whether the task is dated and in scope, so it has an event."""
    # Check `is_deleted` first: a tombstone's other fields are blanked out.
    return not (
        task.is_deleted
        or (task.due_datetime is None and task.due_date is None)
        or not in_scope(task, context.config, context.excluded_projects)
    )


def _follow_task(
    task: Task, event_snapshot: Event | None, context: Context, listed: Event | None = None
) -> list[Intent]:
    """Make the task's event match the task: insert, patch or delete it.

    `event_snapshot` is the task's event as last written, or None if it has
    none. `listed` is the event as the calendar lists it, if it changed.
    """
    if not _wants_event(task, context):
        return [] if event_snapshot is None else [DeleteEventForTask(task.id, event_snapshot)]
    event = event_for(task, context.config, context.names)
    if event_snapshot is None:
        return [InsertEventForTask(task, event)]
    if (
        needs_patch(event, event_snapshot)
        or (listed is not None and generated_edited(listed, event_snapshot))
        or (listed is not None and task.checked and needs_patch(event_snapshot, listed))
    ):
        return [PatchEventForTask(task, replace(event, id=event_snapshot.id))]
    return []
