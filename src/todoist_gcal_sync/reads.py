"""The read module: everything a sync cycle learns from Todoist, the calendar
and the state store, read once before the cycle's first write.

It decides between incremental and full reads, joins both sides' changes
through the mapping into one sync item per task (or per event the user
created), and gathers the facts that span sync items. This is the only code
that reads the ports or the store during a cycle, so the rules see the same
thing in a dry run and a live run.
"""

import hashlib
import json
import logging
from collections.abc import Sized
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

from todoist_gcal_sync.config import Config
from todoist_gcal_sync.domain import (
    CycleRefused,
    DeletedEvent,
    Event,
    EventChanges,
    HistoryCopy,
    Identity,
    Project,
    RecurringCompletion,
    SyncTokenExpired,
    Task,
    TaskChanges,
)
from todoist_gcal_sync.event_content import EventContent, Names, adopted_history_copy
from todoist_gcal_sync.ports import CalendarPort, TodoistPort
from todoist_gcal_sync.scope import excluded_project_ids, new_task_project
from todoist_gcal_sync.state import StateStore, Synced

log = logging.getLogger(__name__)

STARTING_OVER_URL = "https://github.com/QuiteChridi/todoist-gcal-sync#starting-over"

_START_OVER = (
    f"start over with a fresh state, as README › Starting over describes: {STARTING_OVER_URL}"
)


RULES_VERSION = 2
"""Bump when a code change should reach tasks that haven't changed: which
tasks are synced, or what their events contain. The next cycle then reads all
of Todoist once."""


class StateMismatch(CycleRefused):
    """The state store belongs to another calendar or Todoist account than
    the configured one. Its mapping and snapshots say nothing about this
    calendar or account, so acting on them would leave the calendar empty or
    take every synced task's date away."""


MASS_DELETION_MIN_MAPPED = 10
"""The safety net against a mass deletion only holds with at least this many
mapped tasks, so a few tasks can still all be deleted at once."""


class MassDeletion(CycleRefused):
    """A complete listing misses more than half of the mapped tasks' live
    events. That is more likely a calendar that isn't the one the state was
    built for, or emptied by accident, than the user's deletions, which
    would take away every one of those tasks' dates."""


@dataclass(frozen=True)
class ListedCopy:
    """A history copy as last written, and its edit: the copy as the
    calendar lists it, if it changed this cycle."""

    copy: HistoryCopy
    edit: Event | None = None


@dataclass(frozen=True)
class SyncItem:
    """One task and its events: what changed on each side this cycle, and
    the snapshots of the last confirmed write.

    A missing change means unchanged this cycle, not gone: a deleted task is
    a tombstone, and a deleted event a `DeletedEvent`.
    """

    task_id: str | None
    """None for an event the user created, which has no task yet; the event
    is then the item's only side."""
    task: Task | None
    task_snapshot: Task | None
    event: Event | DeletedEvent | None
    event_snapshot: Event | None
    """None when the task has no mapped event."""
    adopted: bool = False
    """Whether the live event is an adoption: the snapshots are the listed
    event and the task as it is now, and the store doesn't hold them yet."""
    history_copies: tuple[ListedCopy, ...] = ()
    adopted_copies: tuple[HistoryCopy, ...] = ()
    """Listed history copies of the task that the store doesn't know."""
    completions: tuple[RecurringCompletion, ...] = ()
    """The occurrences the recurring task completed since its snapshot,
    from the activity log."""

    @property
    def history_occurrences(self) -> frozenset[str]:
        """The occurrences that already have a history copy."""
        return frozenset(
            [
                *(listed.copy.occurrence for listed in self.history_copies),
                *(c.occurrence for c in self.adopted_copies),
            ]
        )


@dataclass(frozen=True)
class Context:
    """Facts that span sync items, fixed for the cycle before any is reconciled."""

    now: datetime
    config: Config
    content: EventContent
    """Builds every event the cycle writes, and reads edits back as tasks."""
    excluded_projects: frozenset[str]
    new_task_project: Project | None
    """Where tasks created from calendar events go; None when creating them
    is off."""
    rules_changed: bool
    """Whether the rules changed since the last cycle, so every event in the
    history window is built again, history copies included."""


@dataclass(frozen=True)
class Commit:
    """What the cycle records once every write succeeded."""

    todoist_token: str
    calendar_token: str
    rules_fingerprint: str
    timezone: str


@dataclass(frozen=True)
class Observation:
    """What a cycle read: whom the state belongs to, its sync items, the
    facts that span them, and what to commit after the writes."""

    identity: Identity
    sync_items: list[SyncItem]
    context: Context
    commit: Commit


def observe(
    todoist: TodoistPort, calendar: CalendarPort, store: StateStore, config: Config, now: datetime
) -> Observation:
    """Read the cycle's changes from both sides and the state store.

    Raises `StateMismatch` before reading any change when the state store
    belongs to another calendar or Todoist account."""
    identity = _check_identity(todoist, calendar, store)
    fingerprint = _rules_fingerprint(config)
    # Incremental sync only reports changed tasks, so when the rules changed,
    # read every task once to apply them to tasks that haven't changed since.
    # A full read is safe: mapped tasks equal their snapshots and cause no writes.
    rules_changed = store.rules_fingerprint() != fingerprint
    token = store.sync_token("todoist")
    full_read_reason = "no sync token yet" if token is None else None
    if full_read_reason is None and rules_changed:
        full_read_reason = "the rules changed"
    task_changes = todoist.fetch_changes(None if full_read_reason else token)
    if full_read_reason is None and task_changes.timezone != (recorded := store.timezone()):
        # Floating times of tasks that didn't change now mean other moments:
        # read every task again, in the new zone.
        full_read_reason = (
            "no time zone recorded yet"
            if recorded is None
            else f"the account's time zone changed from {recorded} to {task_changes.timezone}"
        )
        task_changes = todoist.fetch_changes(None)
    if full_read_reason:
        # A full read lists open tasks only; completed ones within the
        # history window come from their own endpoint.
        since = now - timedelta(days=config.history_window_days)
        task_changes = replace(
            task_changes, tasks=_newest(task_changes.tasks, todoist.completed_tasks(since, now))
        )
        log.debug(
            "Todoist: full read (%s): %s", full_read_reason, count(task_changes.tasks, "task")
        )
    else:
        log.debug("Todoist: incremental read: %s", count(task_changes.tasks, "task"))
    synced = store.synced()
    task_changes = _with_vanished_tasks(
        todoist,
        task_changes,
        synced,
        full_read=bool(full_read_reason),
        cutoff=now - timedelta(days=config.history_window_days),
    )

    calendar_token = store.sync_token("calendar")
    event_changes = calendar.list_changes(calendar_token)
    full_listing = isinstance(event_changes, SyncTokenExpired)
    if full_listing:
        # The full listing reports no deletions, so a mapped event that it
        # leaves out was deleted.
        event_changes = calendar.list_changes(None)
    assert not isinstance(event_changes, SyncTokenExpired)
    if calendar_token is None or full_listing:
        log.debug(
            "calendar: full listing (%s): %s",
            "the sync token expired" if full_listing else "no sync token yet",
            count(event_changes.events, "event"),
        )
    else:
        log.debug(
            "calendar: incremental listing: %s, %s",
            count(event_changes.events, "event"),
            count(event_changes.deleted, "deletion"),
        )

    completions = _recurring_completions(todoist, task_changes.tasks, synced, now)
    sync_items = _join(
        config,
        now,
        task_changes.tasks,
        event_changes,
        synced,
        store.history_copies(),
        completions,
        listing_complete=full_listing,
        rules_changed=rules_changed,
    )
    needs_names = any(_needs_names(item) for item in sync_items)
    # The new-task project is checked every cycle, so a wrong one fails the
    # cycle, and alerts, before an event needs it.
    needs_projects = needs_names or config.create_tasks_from_events
    projects = todoist.projects() if needs_projects else []
    excluded = excluded_project_ids(config, projects) if needs_projects else frozenset[str]()
    context = Context(
        now=now,
        config=config,
        content=EventContent(
            config,
            _names(todoist, task_changes.tasks, sync_items, projects) if needs_names else Names(),
        ),
        excluded_projects=excluded,
        new_task_project=new_task_project(config, projects, excluded)
        if config.create_tasks_from_events
        else None,
        rules_changed=rules_changed,
    )
    return Observation(
        identity,
        sync_items,
        context,
        Commit(
            todoist_token=task_changes.sync_token,
            calendar_token=event_changes.sync_token,
            rules_fingerprint=fingerprint,
            timezone=task_changes.timezone,
        ),
    )


def _with_vanished_tasks(
    todoist: TodoistPort,
    changes: TaskChanges,
    synced: dict[str, Synced],
    *,
    full_read: bool,
    cutoff: datetime,
) -> TaskChanges:
    """`changes` with a tombstone for each mapped task that is gone without
    one: a full read lists no tombstones, and deleting a project reports
    none for its tasks. Todoist confirms each task gone, since a task in an
    archived project is left out of a full read as well. A task completed
    before the history window is left out by design, and never checked:
    its event is no longer synced."""
    listed = {task.id for task in changes.tasks}
    candidates = [
        task_id
        for task_id, stored in synced.items()
        if task_id not in listed
        and (full_read or stored.task.project_id in changes.removed_projects)
        and not (
            stored.task.checked
            and stored.task.completed_at is not None
            and stored.task.completed_at < cutoff
        )
    ]
    if not candidates:
        return changes
    gone = todoist.missing_tasks(candidates)
    log.debug("Todoist: %s gone without a tombstone", count(gone, "task"))
    tombstones = [
        Task(id=task_id, content="", is_deleted=True) for task_id in candidates if task_id in gone
    ]
    return replace(changes, tasks=[*changes.tasks, *tombstones])


def _check_identity(todoist: TodoistPort, calendar: CalendarPort, store: StateStore) -> Identity:
    """The configured identity, if the state store has no other recorded."""
    identity = Identity(calendar.calendar_id, todoist.user_id())
    recorded = store.identity()
    if recorded is None or recorded == identity:
        return identity
    differences: list[str] = []
    if recorded.calendar_id != identity.calendar_id:
        differences.append(
            f"calendar {recorded.calendar_id!r}, but GOOGLE_CALENDAR_ID is {identity.calendar_id!r}"
        )
    if recorded.todoist_user_id != identity.todoist_user_id:
        differences.append(
            f"Todoist account {recorded.todoist_user_id}, but TODOIST_API_TOKEN is for"
            f" account {identity.todoist_user_id}"
        )
    raise StateMismatch(
        f"Refusing to sync: the state belongs to {'; and to '.join(differences)}."
        f" Nothing was written. To sync another calendar or Todoist account, {_START_OVER}"
    )


def count(items: Sized, noun: str) -> str:
    """How many `items`, as "1 task" or "2 tasks"."""
    return f"{len(items)} {noun}{'' if len(items) == 1 else 's'}"


def completed_an_occurrence(task: Task, snapshot: Task | None) -> bool:
    """Whether the recurring task completed an occurrence since its snapshot.
    Todoist then advances the due date but leaves the task unchecked. A
    due date that only moves forward is also what a user reschedule looks
    like, so the completion count rising is the signal."""
    return (
        snapshot is not None
        and not task.is_deleted
        and task.is_recurring
        and not task.checked
        and task.completed_count > snapshot.completed_count
    )


def _rules_fingerprint(config: Config) -> str:
    """Identifies the rules that decide which events exist and what they
    contain: the code's version and the config that feeds them."""
    rules = {
        "version": RULES_VERSION,
        "exclude_projects": sorted(config.exclude_projects),
        "exclude_label": config.exclude_label,
        "history_window_days": config.history_window_days,
        "default_duration_minutes": config.default_duration_minutes,
        "completed_color": config.completed_color,
        "completed_prefix": config.completed_prefix,
        "event_reminders": config.event_reminders,
    }
    return hashlib.sha256(json.dumps(rules, sort_keys=True).encode()).hexdigest()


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


def _recurring_completions(
    todoist: TodoistPort, tasks: list[Task], synced: dict[str, Synced], now: datetime
) -> dict[str, list[RecurringCompletion]]:
    """The activity log's completed occurrences of the tasks that completed
    one. Asks Todoist only when such a task changed."""
    since: dict[str, datetime] = {}
    for task in tasks:
        snapshot = synced[task.id].task if task.id in synced else None
        if snapshot is not None and completed_an_occurrence(task, snapshot):
            since[task.id] = snapshot.updated_at or now
    if not since:
        return {}
    completions: dict[str, list[RecurringCompletion]] = {}
    for completion in todoist.recurring_completions(min(since.values())):
        if completion.task_id in since and completion.completed_at >= since[completion.task_id]:
            completions.setdefault(completion.task_id, []).append(completion)
    return completions


def _join(
    config: Config,
    now: datetime,
    tasks: list[Task],
    event_changes: EventChanges,
    synced: dict[str, Synced],
    copies: list[HistoryCopy],
    completions: dict[str, list[RecurringCompletion]],
    listing_complete: bool,
    rules_changed: bool,
) -> list[SyncItem]:
    """Pair each changed task and each changed event with its counterpart
    through the mapping, and with their snapshots. When the rules changed,
    every task with a history copy gets a sync item, so its copies are
    repainted even if the task is gone.

    A listed event is, in this order: an edit to a known history copy, a
    change to a mapped event, an event the user created (it carries no task
    id, which our own events always do), or our own earlier write that the
    store doesn't know, which is adopted. After a complete listing, a mapped
    event that isn't listed was deleted.
    """
    changed_tasks = {task.id: task for task in tasks}
    task_for_event = {stored.event.id: task_id for task_id, stored in synced.items()}
    known_copies = {copy.event.id: copy for copy in copies}
    changed_events: dict[str, Event | DeletedEvent] = {}
    adopted: dict[str, Event] = {}
    adopted_copies: dict[str, list[HistoryCopy]] = {}
    copy_edits: dict[str, Event] = {}
    created: list[Event] = []
    for event in event_changes.events:
        assert event.id is not None, "listed events have ids"
        if event.id in known_copies:
            copy_edits[event.id] = event
        elif event.id in task_for_event:
            changed_events[task_for_event[event.id]] = event
        elif event.todoist_id is None:
            created.append(event)
        elif event.history_copy:
            # Written at the latest when last updated; the best estimate of
            # its completion there is.
            adopted_copies.setdefault(event.todoist_id, []).append(
                adopted_history_copy(config, event, completed_at=event.updated or now)
            )
        elif (
            event.todoist_id in changed_tasks
            and event.todoist_id not in synced
            and event.todoist_id not in adopted
        ):
            # A live event is adopted only for a task read this cycle and
            # without an event of its own: a full read has every task, and a
            # retried cycle reads again the tasks that it didn't finish.
            adopted[event.todoist_id] = event
            changed_events[event.todoist_id] = event

    deleted = list(event_changes.deleted)
    if listing_complete:
        reported = {change.id for change in [*event_changes.events, *deleted]}
        # Nobody says when they were deleted. The last write to the task's
        # event is the best lower bound, so a task changed since then still
        # counts as changed after the deletion.
        missing = [
            DeletedEvent(stored.event.id, deleted_at=stored.event.updated)
            for stored in synced.values()
            if stored.event.id is not None and stored.event.id not in reported
        ]
        _check_mass_deletion(len(missing), len(synced))
        deleted += missing
    for change in deleted:
        # Unmapped: the echo of our own delete.
        if (task_id := task_for_event.get(change.id)) is not None:
            changed_events[task_id] = change

    copies_of: dict[str, list[ListedCopy]] = {}
    for copy in copies:
        copies_of.setdefault(copy.task_id, []).append(
            ListedCopy(copy, copy_edits.get(copy.event.id or ""))
        )

    def sync_item(task_id: str) -> SyncItem:
        if task_id in adopted:
            task_snapshot, event_snapshot = changed_tasks[task_id], adopted[task_id]
        else:
            stored = synced.get(task_id)
            task_snapshot, event_snapshot = (
                (None, None) if stored is None else (stored.task, stored.event)
            )
        return SyncItem(
            task_id=task_id,
            task=changed_tasks.get(task_id),
            task_snapshot=task_snapshot,
            event=changed_events.get(task_id),
            event_snapshot=event_snapshot,
            adopted=task_id in adopted,
            history_copies=tuple(copies_of.get(task_id, ())),
            adopted_copies=tuple(adopted_copies.get(task_id, ())),
            completions=tuple(completions.get(task_id, ())),
        )

    task_ids = dict.fromkeys(
        [
            *changed_events,
            *(known_copies[id].task_id for id in copy_edits),
            *adopted_copies,
            *changed_tasks,
            *(copy.task_id for copy in copies if rules_changed),
        ]
    )
    return [
        *(
            SyncItem(task_id=None, task=None, task_snapshot=None, event=event, event_snapshot=None)
            for event in created
        ),
        *(sync_item(task_id) for task_id in task_ids),
    ]


def _check_mass_deletion(missing: int, mapped: int) -> None:
    """Refuse to infer the deletion of more than half of the mapped tasks'
    live events. History copies don't count: a missing one removes no date."""
    if mapped < MASS_DELETION_MIN_MAPPED or missing * 2 <= mapped:
        return
    raise MassDeletion(
        f"Refusing to sync: the calendar no longer lists the events of {missing} of {mapped}"
        " synced tasks. Taken as deleted, every one of them would lose its due date in"
        " Todoist, so nothing was written. If GOOGLE_CALENDAR_ID points to another"
        f" calendar, set it back, or {_START_OVER}. If you deleted the events yourself, restore"
        " them from the calendar's trash, wait for one cycle to pass, and delete them"
        " again: deletions the calendar reports as they happen are never refused."
    )


def _named_task(item: SyncItem) -> Task | None:
    """The task whose project and parent the item's event describes, when
    the item changed: the task as it is now, or else its snapshot when only
    its event changed."""
    if item.task is not None:
        return None if item.task.is_deleted else item.task
    return item.task_snapshot if isinstance(item.event, Event) else None


def _needs_names(item: SyncItem) -> bool:
    """Whether the item changed, so its event may be built from names. An
    event the user created gets the content of its new task, and needs the
    project the task goes into."""
    return item.task_id is None or _named_task(item) is not None


def _names(
    todoist: TodoistPort, tasks: list[Task], sync_items: list[SyncItem], projects: list[Project]
) -> Names:
    """The project names, and the titles of the changed tasks and of the
    parents of the changed sync items' tasks."""
    titles = {task.id: task.content for task in tasks if not task.is_deleted}
    named = [task for item in sync_items if (task := _named_task(item)) is not None]
    parents = sorted(
        {task.parent_id for task in named if task.parent_id is not None} - titles.keys()
    )
    if parents:
        titles |= todoist.task_titles(parents)
    return Names(projects={project.id: project.name for project in projects}, tasks=titles)
