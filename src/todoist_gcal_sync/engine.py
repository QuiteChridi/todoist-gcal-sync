"""The sync engine: one cycle of two-way sync between Todoist and the calendar.

A cycle reads both sides' changes, joins them through the mapping into one
sync item per task, then reconciles each sync item on its own into intents
and hands them to the write module before moving on to the next. The rules
never write and never know whether the cycle is a dry run.
"""

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta

from todoist_gcal_sync.config import Config
from todoist_gcal_sync.domain import (
    DeletedEvent,
    Event,
    EventChanges,
    HistoryCopy,
    Project,
    RecurringCompletion,
    SyncTokenExpired,
    Task,
)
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
from todoist_gcal_sync.scope import excluded_project_ids, in_scope
from todoist_gcal_sync.ports import CalendarPort, TodoistPort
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

RULES_VERSION = 2
"""Bump when a code change should reach tasks that haven't changed: which
tasks are synced, or what their events contain. The next cycle then reads all
of Todoist once."""


def _rules_fingerprint(config: Config) -> str:
    """Identifies the rules that decide which events exist and what they
    contain: the code's version and the config that feeds them."""
    rules = {
        "version": RULES_VERSION,
        "exclude_projects": sorted(config.exclude_projects),
        "exclude_label": config.exclude_label,
        "history_window_days": config.history_window_days,
        "default_duration_minutes": config.default_duration_minutes,
    }
    return hashlib.sha256(json.dumps(rules, sort_keys=True).encode()).hexdigest()


def run_cycle(
    todoist: TodoistPort,
    calendar: CalendarPort,
    store: StateStore,
    config: Config,
    clock: Clock,
) -> None:
    fingerprint = _rules_fingerprint(config)
    # Incremental sync only reports changed tasks, so when the rules changed,
    # read every task once to apply them to tasks that haven't changed since.
    # A full read is safe: mapped tasks equal their snapshots and cause no writes.
    token = store.sync_token("todoist") if store.rules_fingerprint() == fingerprint else None
    now = clock()
    task_changes = todoist.fetch_changes(token)
    if token is None:
        # A full read lists open tasks only; completed ones within the
        # history window come from their own endpoint.
        since = now - timedelta(days=config.history_window_days)
        task_changes = replace(task_changes, tasks=_newest(task_changes.tasks, todoist.completed_tasks(since, now)))
    event_changes = calendar.list_changes(store.sync_token("calendar"))
    full_listing = isinstance(event_changes, SyncTokenExpired)
    if full_listing:
        # The full listing reports no deletions, so a mapped event that it
        # leaves out was deleted.
        event_changes = calendar.list_changes(None)
    assert not isinstance(event_changes, SyncTokenExpired)

    adoptions = _adoptions(event_changes, task_changes.tasks, store)
    sync_items = _join(task_changes.tasks, event_changes, store, adoptions, listing_complete=full_listing)
    completions = _recurring_completions(todoist, task_changes.tasks, store, now)
    projects = todoist.projects() if any(not task.is_deleted for task in task_changes.tasks) else []
    context = Context(
        now=now,
        config=config,
        names=_names(todoist, task_changes.tasks, projects),
        excluded_projects=excluded_project_ids(config, projects) if projects else frozenset(),
        completions=completions,
    )
    writes = writes_for(config, todoist, calendar, store)
    for intent in adoptions.intents():
        writes.perform(intent)
    for event in _created_events(event_changes, store, config, now):
        task = new_task_for(event, config)
        writes.perform(CreateTaskForEvent(task, event, lambda t: event_for(t, config, Names())))
    for intent in _edited_history_copies(event_changes, store):
        writes.perform(intent)
    for sync_item in sync_items:
        for intent in _reconcile(sync_item, context):
            writes.perform(intent)
    # Only reached once every write above has succeeded, so a failed cycle
    # is retried in full.
    writes.commit(
        todoist_token=task_changes.sync_token,
        calendar_token=event_changes.sync_token,
        rules_fingerprint=fingerprint,
    )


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
    history_occurrences: frozenset[str] = frozenset()
    """The occurrences that already have a history copy."""


@dataclass(frozen=True)
class Context:
    """Facts that span sync items, fixed for the cycle before any is reconciled."""

    now: datetime
    config: Config
    names: Names
    excluded_projects: frozenset[str]
    completions: dict[str, list[RecurringCompletion]]
    """The completed occurrences of the cycle's recurring tasks that completed
    one, by task id, from the activity log."""


def _newest(open_tasks: list[Task], completed: list[Task]) -> list[Task]:
    """The tasks of both reads, with the more recently updated copy of a task
    that changed between the two reads."""
    by_id = {task.id: task for task in open_tasks}
    for task in completed:
        listed = by_id.get(task.id)
        if listed is None or (task.updated_at or datetime.min.replace(tzinfo=UTC)) >= (
            listed.updated_at or datetime.min.replace(tzinfo=UTC)
        ):
            by_id[task.id] = task
    return list(by_id.values())


def _completed_an_occurrence(task: Task, snapshot: Task | None) -> bool:
    """Whether the recurring task completed an occurrence since its snapshot.
    Todoist then advances the due date but leaves the task unchecked, so
    only the completion count tells it apart from a reschedule."""
    return (
        snapshot is not None
        and not task.is_deleted
        and task.is_recurring
        and not task.checked
        and task.completed_count > snapshot.completed_count
    )


def _recurring_completions(
    todoist: TodoistPort, tasks: list[Task], store: StateStore, now: datetime
) -> dict[str, list[RecurringCompletion]]:
    """The activity log's completed occurrences of the tasks that completed
    one. Asks Todoist only when such a task changed."""
    since: dict[str, datetime] = {}
    for task in tasks:
        snapshot = store.synced_task(task.id)
        if snapshot is not None and _completed_an_occurrence(task, snapshot):
            since[task.id] = snapshot.updated_at or now
    if not since:
        return {}
    completions: dict[str, list[RecurringCompletion]] = {}
    for completion in todoist.recurring_completions(min(since.values())):
        if completion.task_id in since and completion.completed_at >= since[completion.task_id]:
            completions.setdefault(completion.task_id, []).append(completion)
    return completions


def _names(todoist: TodoistPort, tasks: list[Task], projects: list[Project]) -> Names:
    """The project names, and the titles of the changed tasks and their
    parents. Only asks Todoist when a task changed."""
    open_tasks = [task for task in tasks if not task.is_deleted]
    if not open_tasks:
        return Names()
    titles = {task.id: task.content for task in open_tasks}
    parents = sorted({task.parent_id for task in open_tasks if task.parent_id is not None} - titles.keys())
    if parents:
        titles |= todoist.task_titles(parents)
    return Names(projects={project.id: project.name for project in projects}, tasks=titles)


def _created_events(
    event_changes: EventChanges, store: StateStore, config: Config, now: datetime
) -> list[Event]:
    """The events the user created in the calendar: they carry no task id and
    no mapping (our own events always carry one), and they are not older than
    the history window."""
    mapped = set(store.mappings().values())
    cutoff = now - timedelta(days=config.history_window_days)
    return [
        e
        for e in event_changes.events
        if e.todoist_id is None
        and e.id not in mapped
        and (e.start >= cutoff if isinstance(e.start, datetime) else e.start >= cutoff.date())
    ]


def _edited_history_copies(event_changes: EventChanges, store: StateStore) -> list[Intent]:
    """History copies are never edited: restore each one the user changed."""
    intents: list[Intent] = []
    for event in event_changes.events:
        copy = None if event.id is None else store.history_copy(event.id)
        if copy is not None and needs_patch(copy.event, event):
            intents.append(RestoreHistoryCopy(copy.task_id, copy.occurrence, copy.event))
    return intents


@dataclass(frozen=True)
class Adoptions:
    """Events our own earlier writes made but the state store doesn't know:
    the store was lost, or a cycle died between an insert and recording it.
    The rules treat them as already synced, so a dry run sees them too."""

    events: dict[str, Event] = field(default_factory=dict[str, Event])
    """The live event of each task, by task id."""
    tasks: dict[str, Task] = field(default_factory=dict[str, Task])
    """The adopted events' tasks as they are now, which become their snapshots."""
    copies: list[HistoryCopy] = field(default_factory=list[HistoryCopy])

    def intents(self) -> list[Intent]:
        return [
            *(AdoptEvent(self.tasks[task_id], event) for task_id, event in self.events.items()),
            *(AdoptHistoryCopy(copy) for copy in self.copies),
        ]


def _adoptions(event_changes: EventChanges, tasks: list[Task], store: StateStore) -> Adoptions:
    """The listed events that carry a task id but that the store doesn't know.

    A live event is adopted only for a task read this cycle and without an
    event of its own: a full read has every task, and a retried cycle reads
    again the tasks that it didn't finish."""
    by_id = {task.id: task for task in tasks}
    mappings = store.mappings()
    mapped = set(mappings.values())
    adopted = Adoptions()
    for event in event_changes.events:
        if event.id is None or event.todoist_id is None or event.id in mapped:
            continue
        if event.history_copy:
            if store.history_copy(event.id) is None:
                # Occurrences are named by their start in UTC, as the copies are written.
                start = event.start.astimezone(UTC) if isinstance(event.start, datetime) else event.start
                adopted.copies.append(HistoryCopy(event.todoist_id, start.isoformat(), event))
        elif (
            event.todoist_id in by_id
            and event.todoist_id not in mappings
            and event.todoist_id not in adopted.events
        ):
            adopted.events[event.todoist_id] = event
            adopted.tasks[event.todoist_id] = by_id[event.todoist_id]
    return adopted


def _join(
    tasks: list[Task],
    event_changes: EventChanges,
    store: StateStore,
    adoptions: Adoptions,
    listing_complete: bool,
) -> list[SyncItem]:
    """Pair each changed task and each changed event with its counterpart
    through the mapping, and read their snapshots.

    After a complete listing, a mapped event that isn't listed was deleted.
    """
    task_for_event = {event_id: task_id for task_id, event_id in store.mappings().items()}
    task_for_event |= {event.id: task_id for task_id, event in adoptions.events.items() if event.id is not None}
    event_side: list[Event | DeletedEvent] = [*event_changes.events, *event_changes.deleted]
    if listing_complete:
        reported = {change.id for change in event_side}
        # Nobody says when they were deleted. The last write to the task's
        # event is the best lower bound, so a task changed since then still
        # counts as changed after the deletion.
        event_side += [
            DeletedEvent(event_id, deleted_at=_last_written(store, task_id))
            for event_id, task_id in task_for_event.items()
            if event_id not in reported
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
            task_snapshot=store.synced_task(task_id) or adoptions.tasks.get(task_id),
            event=changed_events.get(task_id),
            event_snapshot=store.synced_event(task_id) or adoptions.events.get(task_id),
            history_occurrences=frozenset(store.history_occurrences(task_id))
            | {copy.occurrence for copy in adoptions.copies if copy.task_id == task_id},
        )
        # Event-side changes first, as the old deletion pass ran first. Only
        # the order of writes within a failed cycle depends on it.
        for task_id in dict.fromkeys([*changed_events, *changed_tasks])
    ]


def _last_written(store: StateStore, task_id: str) -> datetime | None:
    event = store.synced_event(task_id)
    return None if event is None else event.updated


def _reconcile(sync_item: SyncItem, context: Context) -> list[Intent]:
    """Decide the writes that bring the sync item's two sides together."""
    if _completed_before_history_window(sync_item, context):
        return []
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
    if snapshot is None or not _completed_an_occurrence(task, snapshot) or not _wants_event(task, context):
        return []
    completions = context.completions.get(task.id)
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
