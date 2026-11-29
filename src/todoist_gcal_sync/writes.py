"""The write module: every write a sync cycle makes, to Todoist, the calendar
and the state store.

The sync rules decide intents, named after sync outcomes; the write module
carries them out. Live, it performs each write and records the confirmed
result in the state store. In a dry run it only logs the planned write and
records nothing, so going live repeats the plan. This is the only place that
knows whether the cycle is a dry run.

Writes that depend on each other's results are one intent, so a dry run never
has to make up a result.
"""

import logging
from dataclasses import dataclass, replace
from typing import Protocol

from todoist_gcal_sync.config import Config
from todoist_gcal_sync.domain import Event, HistoryCopy, Identity, Project, Task
from todoist_gcal_sync.event_content import EventContent
from todoist_gcal_sync.ports import CalendarPort, TodoistPort
from todoist_gcal_sync.state import StateStore

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class InsertEventForTask:
    task: Task
    event: Event

    def describe(self) -> str:
        return f"insert event {self.event.summary!r} at {self.event.start} for task {self.task.id}"

    def carry_out(self, todoist: TodoistPort, calendar: CalendarPort, store: StateStore) -> None:
        store.record_synced(self.task, calendar.insert_event(self.event))


@dataclass(frozen=True)
class AdoptEvent:
    """The task already has an event the state store doesn't know, as after
    losing the store or a cycle that died between inserting and recording:
    the pair is recorded as synced, and the next rules bring them together."""

    task: Task
    event: Event

    def describe(self) -> str:
        return f"adopt event {self.event.id} as the event of task {self.task.id}"

    def carry_out(self, todoist: TodoistPort, calendar: CalendarPort, store: StateStore) -> None:
        store.record_synced(self.task, self.event)


@dataclass(frozen=True)
class AdoptHistoryCopy:
    """An event that is a history copy the state store doesn't know."""

    copy: HistoryCopy

    def describe(self) -> str:
        return f"adopt event {self.copy.event.id} as the history copy of task {self.copy.task_id}"

    def carry_out(self, todoist: TodoistPort, calendar: CalendarPort, store: StateStore) -> None:
        store.record_history_copy(self.copy)


@dataclass(frozen=True)
class PatchEventForTask:
    task: Task
    event: Event

    def describe(self) -> str:
        return f"patch event {self.event.id} to {self.event.summary!r} at {self.event.start} for task {self.task.id}"

    def carry_out(self, todoist: TodoistPort, calendar: CalendarPort, store: StateStore) -> None:
        store.record_synced(self.task, calendar.patch_event(self.event))


@dataclass(frozen=True)
class UpdateTaskFromEvent:
    """The user edited the task's event: the task becomes `after`, and `event`
    as the calendar lists it is the new snapshot."""

    before: Task
    after: Task
    event: Event

    def describe(self) -> str:
        return f"update task {self.after.id} to {self.after.content!r} from its edited event {self.event.id}"

    def carry_out(self, todoist: TodoistPort, calendar: CalendarPort, store: StateStore) -> None:
        todoist.edit_task(self.before, self.after)
        store.record_synced(self.after, self.event)


@dataclass(frozen=True)
class CompleteTaskFromEvent:
    """The user gave the open task's event the completed color: the task becomes `after`
    (the edits made to the event, if any) and is completed.

    A recurring task completes an occurrence and moves on, so its event and
    snapshots are left for the next cycle to follow, like any recurring
    completion in Todoist. Otherwise the event becomes `wanted`."""

    before: Task
    after: Task
    wanted: Event

    def describe(self) -> str:
        return f"complete task {self.after.id} from its event {self.wanted.id} given the completed color"

    def carry_out(self, todoist: TodoistPort, calendar: CalendarPort, store: StateStore) -> None:
        if self.after != self.before:
            todoist.edit_task(self.before, self.after)
        closed = todoist.close_task(self.after.id)
        if self.after.is_recurring:
            return
        patched = calendar.patch_event(self.wanted)
        store.record_synced(
            replace(self.after, checked=closed.checked, completed_at=closed.completed_at), patched
        )


@dataclass(frozen=True)
class ReopenTaskFromEvent:
    """The user took the completed color off the task's event: the task is
    reopened and the event becomes `wanted`."""

    task: Task
    wanted: Event

    def describe(self) -> str:
        return f"reopen task {self.task.id} from its event {self.wanted.id} that lost the completed color"

    def carry_out(self, todoist: TodoistPort, calendar: CalendarPort, store: StateStore) -> None:
        todoist.reopen_task(self.task.id)
        patched = calendar.patch_event(self.wanted)
        store.record_synced(replace(self.task, checked=False, completed_at=None), patched)


@dataclass(frozen=True)
class RestoreHistoryCopy:
    """The user edited a history copy, which is never edited: it is patched
    back to `event`, what was written, or repainted in the current
    completed color and prefix."""

    copy: HistoryCopy
    event: Event

    def describe(self) -> str:
        return f"restore edited history copy {self.event.id} ({self.event.summary!r}) of task {self.copy.task_id}"

    def carry_out(self, todoist: TodoistPort, calendar: CalendarPort, store: StateStore) -> None:
        store.record_history_copy(replace(self.copy, event=calendar.patch_event(self.event)))


@dataclass(frozen=True)
class RepaintHistoryCopy:
    """The rules changed, such as the completed color or prefix: the history
    copy is patched to `event`, its look under the new rules."""

    copy: HistoryCopy
    event: Event

    def describe(self) -> str:
        return f"repaint history copy {self.event.id} as {self.event.summary!r} for task {self.copy.task_id}"

    def carry_out(self, todoist: TodoistPort, calendar: CalendarPort, store: StateStore) -> None:
        store.record_history_copy(replace(self.copy, event=calendar.patch_event(self.event)))


@dataclass(frozen=True)
class CreateTaskForEvent:
    """The user created an event: its task is created in `project`, and the
    event gets the task's id and the content generated for it."""

    task: Task
    project: Project
    event: Event
    content: EventContent
    """Builds the event of the created task."""

    def describe(self) -> str:
        return f"create task {self.task.content!r} in {self.project.name!r} for new event {self.event.id}"

    def carry_out(self, todoist: TodoistPort, calendar: CalendarPort, store: StateStore) -> None:
        created = todoist.create_task(self.task, self.project.id)
        # Mapped before the patch, so a retry after a failed patch doesn't
        # create the task again; the next listing of the task finishes the patch.
        store.record_synced(created, self.event)
        patched = calendar.patch_event(self.content.live_event(created, id=self.event.id))
        store.record_synced(created, patched)


@dataclass(frozen=True)
class InsertHistoryCopy:
    """An occurrence of a recurring task was completed; the copy's event is
    not inserted yet."""

    copy: HistoryCopy

    def describe(self) -> str:
        event = self.copy.event
        return (
            f"insert history copy {event.summary!r} at {event.start} for task {self.copy.task_id}"
        )

    def carry_out(self, todoist: TodoistPort, calendar: CalendarPort, store: StateStore) -> None:
        store.record_history_copy(replace(self.copy, event=calendar.insert_event(self.copy.event)))


@dataclass(frozen=True)
class DeleteEventForTask:
    """The task was deleted or lost its date."""

    task_id: str
    event: Event

    def describe(self) -> str:
        return f"delete event {self.event.id} ({self.event.summary!r}) for task {self.task_id}"

    def carry_out(self, todoist: TodoistPort, calendar: CalendarPort, store: StateStore) -> None:
        assert self.event.id is not None
        calendar.delete_event(self.event.id)
        store.forget_task(self.task_id)


@dataclass(frozen=True)
class RemoveDueDateForDeletedEvent:
    task_id: str
    event_id: str

    def describe(self) -> str:
        return (
            f"remove the due date of task {self.task_id}, whose event {self.event_id} was deleted"
        )

    def carry_out(self, todoist: TodoistPort, calendar: CalendarPort, store: StateStore) -> None:
        todoist.remove_due_date(self.task_id)
        store.forget_task(self.task_id)


@dataclass(frozen=True)
class KeepDateAfterEventDeleted:
    """The task changed after its event was deleted, so it keeps its date.
    Only the mapping is forgotten; the task gets a new event."""

    task_id: str
    event_id: str

    def describe(self) -> str:
        return (
            f"keep the date of task {self.task_id}, which changed after its event {self.event_id}"
            " was deleted"
        )

    def carry_out(self, todoist: TodoistPort, calendar: CalendarPort, store: StateStore) -> None:
        store.forget_task(self.task_id)


type Intent = (
    AdoptEvent
    | AdoptHistoryCopy
    | CreateTaskForEvent
    | UpdateTaskFromEvent
    | CompleteTaskFromEvent
    | ReopenTaskFromEvent
    | RestoreHistoryCopy
    | RepaintHistoryCopy
    | InsertEventForTask
    | InsertHistoryCopy
    | PatchEventForTask
    | DeleteEventForTask
    | RemoveDueDateForDeletedEvent
    | KeepDateAfterEventDeleted
)


class Writes(Protocol):
    def record_identity(self, identity: Identity) -> None:
        """Record which calendar and Todoist account the state belongs to,
        or nothing in a dry run."""
        ...

    def perform(self, intent: Intent) -> None:
        """Carry out the intent, or only log it in a dry run."""
        ...

    def commit(
        self, todoist_token: str, calendar_token: str, rules_fingerprint: str, timezone: str
    ) -> None:
        """Advance both sync tokens, and record the rules and the account's
        time zone they advanced under, or nothing in a dry run. Called last,
        once every intent of the cycle was performed; a failed write never
        reaches it, so a failed cycle is retried in full."""
        ...


def writes_for(
    config: Config, todoist: TodoistPort, calendar: CalendarPort, store: StateStore
) -> Writes:
    return DryRunWrites() if config.dry_run else LiveWrites(todoist, calendar, store)


class LiveWrites:
    def __init__(self, todoist: TodoistPort, calendar: CalendarPort, store: StateStore) -> None:
        self._todoist = todoist
        self._calendar = calendar
        self._store = store

    def record_identity(self, identity: Identity) -> None:
        if self._store.identity() != identity:
            self._store.record_identity(identity)

    def perform(self, intent: Intent) -> None:
        # Each intent records its write as soon as its side confirms it, so a
        # retry after a failed cycle compares against what was really written
        # and neither repeats nor duplicates it.
        intent.carry_out(self._todoist, self._calendar, self._store)
        log.info("%s", intent.describe())

    def commit(
        self, todoist_token: str, calendar_token: str, rules_fingerprint: str, timezone: str
    ) -> None:
        # Our own writes come back in the next listing; echo suppression
        # against the stored snapshots arrives with the Calendar → Todoist
        # rules.
        self._store.set_sync_tokens(
            todoist=todoist_token,
            calendar=calendar_token,
            rules_fingerprint=rules_fingerprint,
            timezone=timezone,
        )


class DryRunWrites:
    def record_identity(self, identity: Identity) -> None:
        pass

    def perform(self, intent: Intent) -> None:
        log.info("dry run: would %s", intent.describe())

    def commit(
        self, todoist_token: str, calendar_token: str, rules_fingerprint: str, timezone: str
    ) -> None:
        # Leave the tokens alone so going live repeats this plan.
        pass
