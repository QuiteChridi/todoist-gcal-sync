"""The sync engine: one cycle of two-way sync between Todoist and the calendar.

A cycle reads both sides' changes and the state store once, through the read
module, as one sync item per task and per event the user created. It then
reconciles each sync item on its own into intents and hands them to the
write module before moving on to the next. The rules never read or write,
and never know whether the cycle is a dry run.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from todoist_gcal_sync.config import Config
from todoist_gcal_sync.domain import DeletedEvent, Event, RecurringCompletion, Task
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
    RepaintHistoryCopy,
    RestoreHistoryCopy,
    UpdateTaskFromEvent,
    writes_for,
)

Clock = Callable[[], datetime]

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class NoWrites:
    """The rules decided that a sync item needs no writes, and why."""

    reason: str


type Plan = list[Intent] | NoWrites
"""What the rules decided for a sync item: its writes, at least one, or
none and why."""


def _prepend(intents: list[Intent], plan: Plan) -> Plan:
    """`intents` followed by the writes of `plan`."""
    if isinstance(plan, NoWrites):
        return intents or plan
    return [*intents, *plan]


def run_cycle(
    todoist: TodoistPort,
    calendar: CalendarPort,
    store: StateStore,
    config: Config,
    clock: Clock,
) -> None:
    observation = observe(todoist, calendar, store, config, clock())
    writes = writes_for(config, todoist, calendar, store)
    # Before the first write: a cycle that fails partway still leaves mappings.
    writes.record_identity(observation.identity)
    for sync_item in observation.sync_items:
        plan = _reconcile(sync_item, observation.context)
        if isinstance(plan, NoWrites):
            log.debug("%s: no writes, %s", _describe(sync_item), plan.reason)
            continue
        log.debug("%s: %d write%s", _describe(sync_item), len(plan), "" if len(plan) == 1 else "s")
        for intent in plan:
            writes.perform(intent)
    # Only reached once every write above has succeeded, so a failed cycle
    # is retried in full.
    commit = observation.commit
    writes.commit(
        todoist_token=commit.todoist_token,
        calendar_token=commit.calendar_token,
        rules_fingerprint=commit.rules_fingerprint,
        timezone=commit.timezone,
    )


def _describe(sync_item: SyncItem) -> str:
    """The sync item, and the sides it changed on, for the log."""
    if sync_item.task_id is None:
        assert sync_item.event is not None
        return f"new event {sync_item.event.id}"
    sides = [
        side
        for side, changed in [
            ("Todoist", sync_item.task is not None),
            ("the calendar", sync_item.event is not None),
        ]
        if changed
    ]
    changed = f"changed in {' and '.join(sides)}" if sides else "its history copies"
    return f"task {sync_item.task_id}, {changed}"


def _reconcile(sync_item: SyncItem, context: Context) -> Plan:
    """Decide the writes that bring the sync item's sides together. Adoptions
    come first, so the store knows the adopted events before the other writes."""
    return _prepend(
        [*_adoptions(sync_item), *_known_history_copies(sync_item, context)],
        _rules(sync_item, context),
    )


def _adoptions(sync_item: SyncItem) -> list[Intent]:
    intents: list[Intent] = []
    if sync_item.adopted:
        assert sync_item.task_snapshot is not None and sync_item.event_snapshot is not None
        intents.append(AdoptEvent(sync_item.task_snapshot, sync_item.event_snapshot))
    return [*intents, *(AdoptHistoryCopy(copy) for copy in sync_item.adopted_copies)]


def _known_history_copies(sync_item: SyncItem, context: Context) -> list[Intent]:
    """History copies are never edited: restore each one the user changed.
    When the rules changed, each copy in the history window is repainted too."""
    content = context.content
    cutoff = context.now - timedelta(days=context.config.history_window_days)
    intents: list[Intent] = []
    for listed in sync_item.history_copies:
        copy = listed.copy
        wanted = copy.event
        if context.rules_changed and copy.completed_at >= cutoff:
            wanted = content.repainted_history_copy(copy)
        if listed.edit is not None:
            if content.needs_patch(wanted, listed.edit):
                intents.append(RestoreHistoryCopy(copy, wanted))
        elif content.needs_patch(wanted, copy.event):
            intents.append(RepaintHistoryCopy(copy, wanted))
    return intents


def _task_for_created_event(event: Event, context: Context) -> Plan:
    """The user created the event: it gets a task in the new-task project,
    unless creating tasks from events is off or the event is older than the
    history window."""
    project = context.new_task_project
    if project is None:
        return NoWrites("creating tasks from events is off")
    cutoff = context.now - timedelta(days=context.config.history_window_days)
    if event.start < cutoff if isinstance(event.start, datetime) else event.start < cutoff.date():
        return NoWrites("the event is older than the history window")
    return [
        CreateTaskForEvent(
            context.content.task_for_created_event(event), project, event, context.content
        )
    ]


def _rules(sync_item: SyncItem, context: Context) -> Plan:
    task, event = sync_item.task, sync_item.event
    if sync_item.task_id is None:
        assert isinstance(event, Event)
        return _task_for_created_event(event, context)
    if task is None and event is None:
        return NoWrites("its history copies are as written")
    if _completed_before_history_window(sync_item, context):
        return NoWrites("completed before the history window")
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
        return _prepend(
            [KeepDateAfterEventDeleted(task.id, event.id)], _follow_task(task, None, context)
        )
    snapshot = sync_item.event_snapshot
    if task is None:
        # A changed event reaches a sync item through its mapping, which is
        # recorded together with both snapshots.
        assert isinstance(event, Event)
        assert snapshot is not None
        assert sync_item.task_snapshot is not None
        return _follow_event(
            sync_item.task_snapshot, sync_item.task_snapshot, event, snapshot, context
        )
    if _calendar_wins(sync_item, context):
        assert isinstance(event, Event)
        assert snapshot is not None
        assert sync_item.task_snapshot is not None
        return _prepend(
            _history_copies(sync_item, task, context),
            _follow_event(task, sync_item.task_snapshot, event, snapshot, context, conflict=True),
        )
    return _prepend(
        _history_copies(sync_item, task, context), _follow_task(task, snapshot, context, event)
    )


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
    content = context.content
    if task_snapshot.checked:
        return content.lost_completed_color(event, snapshot)
    return (
        content.shows_completed(event)
        or content.task_after_edit(task_snapshot, event, snapshot) is not None
    )


def _follow_event(
    task: Task,
    task_snapshot: Task,
    event: Event,
    snapshot: Event,
    context: Context,
    conflict: bool = False,
) -> Plan:
    """Make the task match the user's edits to its event.

    `task` is the task as it is now, `task_snapshot` as last synced; they
    differ when the task changed too and the event's edit wins."""
    content = context.content
    if task_snapshot.checked:
        return _locked_event(task, event, snapshot, context)
    after = content.task_after_edit(task, event, snapshot)
    if content.shows_completed(event):
        target = after or task
        wanted = content.live_event(replace(target, checked=True), id=snapshot.id)
        return [CompleteTaskFromEvent(task, target, wanted)]
    if after is None:
        if conflict:
            # The edit leaves the task as it is now: only the event follows.
            return _follow_task(task, snapshot, context, event)
        if content.only_generated_edited(event, snapshot):
            return [PatchEventForTask(task, content.live_event(task, id=snapshot.id))]
        if not content.needs_patch(event, snapshot):
            return NoWrites("echo of our own write")
        return NoWrites("the event's edits are to fields the sync doesn't read")
    # The event keeps what it generates, and shows the task's new title.
    wanted = content.live_event(after, id=snapshot.id)
    intents: list[Intent] = [UpdateTaskFromEvent(task, after, event)]
    if content.needs_patch(wanted, event):
        intents.append(PatchEventForTask(after, wanted))
    return intents


def _locked_event(task: Task, event: Event, snapshot: Event, context: Context) -> Plan:
    """A completed task's event takes no edits but its color: taking the
    completed color off reopens the task, and anything else is overwritten.

    `task` is the task as it is now, so a reopened event shows it as it is."""
    content = context.content
    if content.lost_completed_color(event, snapshot):
        reopened = replace(task, checked=False, completed_at=None)
        return [ReopenTaskFromEvent(task, content.live_event(reopened, id=snapshot.id))]
    wanted = content.live_event(task, id=snapshot.id)
    if content.needs_patch(wanted, event):
        return [PatchEventForTask(task, wanted)]
    if not content.needs_patch(event, snapshot):
        return NoWrites("echo of our own write")
    return NoWrites("the completed task's event already shows it")


def _history_copies(sync_item: SyncItem, task: Task, context: Context) -> list[Intent]:
    """A history copy for each occurrence of the recurring task that was
    completed and has none yet, so no signal leaves a duplicate.

    The activity log names the completed occurrences. If it doesn't have the
    completion (yet), the occurrence is the due date the task had at its last
    sync."""
    snapshot = sync_item.task_snapshot
    if (
        snapshot is None
        or not completed_an_occurrence(task, snapshot)
        or not _wants_event(task, context)
    ):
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
        copy = context.content.history_copy(task, completion)
        if copy.occurrence not in known:
            known.add(copy.occurrence)
            intents.append(InsertHistoryCopy(copy))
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
    return (
        task is not None
        and task.checked
        and task.completed_at is not None
        and task.completed_at < cutoff
    )


def _wants_event(task: Task, context: Context) -> bool:
    """Whether the task is dated and in scope, so it has an event."""
    return _why_no_event(task, context) is None


def _why_no_event(task: Task, context: Context) -> str | None:
    """Why the task has no event, or None if it has one."""
    # Check `is_deleted` first: a tombstone's other fields are blanked out.
    if task.is_deleted:
        return "the task is deleted"
    if task.due_datetime is None and task.due_date is None:
        return "the task has no date"
    if not in_scope(task, context.config, context.excluded_projects):
        return "the task is excluded"
    return None


def _follow_task(
    task: Task, event_snapshot: Event | None, context: Context, listed: Event | None = None
) -> Plan:
    """Make the task's event match the task: insert, patch or delete it.

    `event_snapshot` is the task's event as last written, or None if it has
    none. `listed` is the event as the calendar lists it, if it changed.
    """
    if (no_event := _why_no_event(task, context)) is not None:
        if event_snapshot is None:
            return NoWrites(no_event)
        return [DeleteEventForTask(task.id, event_snapshot)]
    content = context.content
    if event_snapshot is None:
        return [InsertEventForTask(task, content.live_event(task))]
    event = content.live_event(task, id=event_snapshot.id)
    if (
        content.needs_patch(event, event_snapshot)
        or (listed is not None and content.generated_edited(listed, event_snapshot))
        or (listed is not None and task.checked and content.needs_patch(event_snapshot, listed))
    ):
        return [PatchEventForTask(task, event)]
    if listed is not None and not content.needs_patch(listed, event_snapshot):
        return NoWrites("echo of our own write")
    return NoWrites("its event already shows the task")
