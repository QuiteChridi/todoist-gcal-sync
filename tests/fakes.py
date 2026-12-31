"""In-memory stand-ins for Todoist and Google Calendar.

They behave like the real APIs where the sync engine can tell: they issue
sync tokens and return only what changed since a token, and the calendar
assigns ids, etags and `updated` timestamps on write and reports the sync's
own writes back on the next listing.

The Todoist fake copies these behaviors of the real API, measured with
`scripts/probe_todoist_sync.py` and `scripts/probe_recurring_reschedule.py`:

- A deleted task comes back as a blanked-out tombstone. Its content, due
  date and project are dummies; only `id` and `is_deleted` can be trusted.
- Completing an occurrence of a recurring task keeps `checked` false: the
  due date advances to the next occurrence and `completed_count` rises.
- Such completions are missing from `/tasks/completed/by_completion_date`;
  only the activity log lists them with the completed occurrence's date.
- An `item_update` keeps a recurrence only when `due.string` carries the
  rule. A new date sent without it, even with `is_recurring: true`, makes
  the task a one-off.

- Deleting a project deletes its tasks without a tombstone for any of
  them; incremental sync reports only the deleted project. Archiving a
  project reports only the archived project too, and a full read leaves
  its tasks out, though they are still there. Deleting a parent task does
  report a tombstone for each subtask.
- A single-task read answers 404 for a deleted task, also one deleted
  with its project, and 200 for a completed task or one in an archived
  project.
- A write to a deleted task (`item_update`, `item_close`,
  `item_uncomplete`) is rejected with `ITEM_NOT_FOUND`. Undating one
  counts as done, as `remove_due_date` promises.

Not probed, but documented by Todoist: a full sync lists active tasks only,
so deleted tasks show up as tombstones in incremental sync alone.

Not probed: a task added with a naive `due_datetime` has a floating time,
read in the account's `timezone`, which tests change to model travel.
Changing it changes no task, so incremental reads report none; Todoist
documents no task change for it either. Like the adapter, an edit to a
floating task is written back as floating time in the account's zone then.
"""

from dataclasses import replace
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from todoist_gcal_sync.domain import (
    DeletedEvent,
    Event,
    EventChanges,
    Project,
    RecurringCompletion,
    SyncTokenExpired,
    Task,
    TaskChanges,
)

INBOX = "inbox"


class TaskNotFound(Exception):
    """Todoist rejected a write to a task that is gone."""


class FakeTodoist:
    def __init__(self, now: datetime, user_id: str = "1001") -> None:
        self.now = now
        """The time stamped on changes; tests move it to order changes."""
        self._user_id = user_id
        self.timezone = "UTC"
        """The account's time zone, an IANA name."""
        self._version = 0
        self._tasks: dict[str, Task] = {}
        self._changed_at: dict[str, int] = {}
        self._projects: dict[str, Project] = {INBOX: Project(INBOX, "Inbox", is_inbox=True)}
        self._repeat_days: dict[str, int] = {}
        self._created = 0
        self._completions: list[RecurringCompletion] = []
        self._removed_projects: dict[str, int] = {}
        """Deleted or archived projects, by the version that removed them."""
        self._archived: set[str] = set()
        self.missing_task_checks: list[list[str]] = []
        """The task ids of each `missing_tasks` call."""
        self.activity_log_lags = False
        """Whether the activity log leaves out completions, as if it lagged."""

    # -- what the user does in Todoist --

    def add_project(self, id: str, name: str, parent_id: str | None = None) -> None:
        self._projects[id] = Project(id, name, parent_id)

    def rename_project(self, id: str, name: str) -> None:
        self._projects[id] = replace(self._projects[id], name=name)

    def delete_project(self, id: str) -> None:
        """Delete a project and its tasks. Like the real API, incremental
        sync reports the project alone: no tombstone for its tasks."""
        for task in list(self._tasks.values()):
            if task.project_id == id:
                self._tasks[task.id] = Task(id=task.id, content="", is_deleted=True)
        del self._projects[id]
        self._remove_project(id)

    def archive_project(self, id: str) -> None:
        """Archive a project. Like the real API, incremental sync reports the
        project alone, and a full read leaves its tasks out."""
        del self._projects[id]
        self._archived.add(id)
        self._remove_project(id)

    def _remove_project(self, id: str) -> None:
        self._version += 1
        self._removed_projects[id] = self._version

    def add_task(
        self,
        id: str,
        content: str,
        due_datetime: datetime | None = None,
        due_date: date | None = None,
        duration_minutes: int | None = None,
        description: str = "",
        project_id: str = INBOX,
        labels: tuple[str, ...] = (),
        parent_id: str | None = None,
        repeat_days: int | None = None,
    ) -> Task:
        task = Task(
            id=id,
            content=content,
            due_datetime=due_datetime,
            due_date=due_date,
            duration_minutes=duration_minutes,
            description=description,
            project_id=project_id,
            labels=labels,
            parent_id=parent_id,
            updated_at=self.now,
            is_recurring=repeat_days is not None,
            due_string=None if repeat_days is None else f"every {repeat_days} days",
            due_lang=None if repeat_days is None else "en",
        )
        if repeat_days is not None:
            self._repeat_days[id] = repeat_days
        self._store(task)
        return self._read(task)

    def update_task(self, id: str, **changes: Any) -> Task:
        """Change fields of a task, e.g. `content` or `due_datetime`."""
        task = replace(self._tasks[id], **changes, updated_at=self.now)
        self._store(task)
        return self._read(task)

    def complete_task(self, id: str) -> Task:
        """Complete a task. Like the real API, it keeps its due date. An
        occurrence of a recurring task stays unchecked, and its due date
        advances, while its completion count rises and the activity log
        records the occurrence."""
        task = self._tasks[id]
        if task.is_recurring:
            step = timedelta(days=self._repeat_days[id])
            self._completions.append(
                RecurringCompletion(
                    id, self.now, due_datetime=self._read(task).due_datetime, due_date=task.due_date
                )
            )
            return self.update_task(
                id,
                due_datetime=None if task.due_datetime is None else task.due_datetime + step,
                due_date=None if task.due_date is None else task.due_date + step,
                completed_count=task.completed_count + 1,
            )
        return self.update_task(id, checked=True, completed_at=self.now)

    def reopen_task(self, task_id: str) -> None:
        self._live(task_id)
        self.update_task(task_id, checked=False, completed_at=None)

    def delete_task(self, id: str) -> None:
        """Delete a task. Like the real API, incremental sync then reports a
        blanked-out tombstone: only `id` and `is_deleted` are meaningful."""
        self._store(Task(id=id, content="", is_deleted=True))

    def tasks(self) -> list[Task]:
        return [self._read(t) for t in self._tasks.values() if not t.is_deleted]

    # -- TodoistPort --

    def user_id(self) -> str:
        return self._user_id

    def fetch_changes(self, sync_token: str | None) -> TaskChanges:
        since = -1 if sync_token is None else int(sync_token)
        changed = [t for t in self._tasks.values() if self._changed_at[t.id] > since]
        if sync_token is None:
            # Like the real API, a full read lists open tasks only, and no
            # deleted ones or ones in archived projects.
            changed = [
                t
                for t in changed
                if not t.checked and not t.is_deleted and t.project_id not in self._archived
            ]
        return TaskChanges(
            tasks=[self._read(t) for t in changed],
            sync_token=str(self._version),
            timezone=self.timezone,
            removed_projects=frozenset(p for p, v in self._removed_projects.items() if v > since),
        )

    def completed_tasks(self, since: datetime, until: datetime) -> list[Task]:
        return [
            self._read(t)
            for t in self._tasks.values()
            if t.checked and t.completed_at is not None and since <= t.completed_at <= until
        ]

    def recurring_completions(self, since: datetime) -> list[RecurringCompletion]:
        if self.activity_log_lags:
            return []
        return [c for c in self._completions if c.completed_at >= since]

    def projects(self) -> list[Project]:
        return list(self._projects.values())

    def missing_tasks(self, task_ids: list[str]) -> frozenset[str]:
        self.missing_task_checks.append(task_ids)
        return frozenset(
            id for id in task_ids if id not in self._tasks or self._tasks[id].is_deleted
        )

    def task_titles(self, task_ids: list[str]) -> dict[str, str]:
        tasks = {t.id: t for t in self.tasks()}
        return {id: tasks[id].content for id in task_ids if id in tasks}

    def create_task(self, task: Task, project_id: str) -> Task:
        self._created += 1
        return self.add_task(
            f"new{self._created}",
            task.content,
            due_datetime=task.due_datetime,
            due_date=task.due_date,
            duration_minutes=task.duration_minutes,
            project_id=project_id,
        )

    def edit_task(self, before: Task, after: Task) -> None:
        current = self._live(before.id)
        due = after.due_datetime
        if (
            due is not None
            and current.due_datetime is not None
            and current.due_datetime.tzinfo is None
        ):
            due = due.astimezone(ZoneInfo(self.timezone)).replace(tzinfo=None)
        changes: dict[str, Any] = {
            "content": after.content,
            "due_datetime": due,
            "due_date": after.due_date,
            "duration_minutes": after.duration_minutes,
        }
        if current.is_recurring and after.due_string is None:
            # Like the real API: a new date sent without the rule in
            # `due.string` makes the task a one-off.
            changes |= {"is_recurring": False}
        self.update_task(before.id, **changes)

    def remove_due_date(self, task_id: str) -> None:
        task = self._tasks.get(task_id)
        if task is None or task.is_deleted:
            return  # Gone counts as undated, as the port says.
        self.update_task(task_id, due_datetime=None, due_date=None)

    def close_task(self, task_id: str) -> Task:
        self._live(task_id)
        return self.complete_task(task_id)

    def _live(self, task_id: str) -> Task:
        """The task a write goes to; like the real API, a write to a deleted
        task is rejected."""
        task = self._tasks.get(task_id)
        if task is None or task.is_deleted:
            raise TaskNotFound(task_id)
        return task

    def _read(self, task: Task) -> Task:
        """The task as Todoist reports it: a floating time in the account's zone."""
        due = task.due_datetime
        if due is None or due.tzinfo is not None:
            return task
        return replace(task, due_datetime=due.replace(tzinfo=ZoneInfo(self.timezone)))

    def _store(self, task: Task) -> None:
        self._version += 1
        self._tasks[task.id] = task
        self._changed_at[task.id] = self._version


class CalendarUnavailable(Exception):
    pass


class FakeCalendar:
    def __init__(
        self, now: datetime, calendar_id: str = "todoist@group.calendar.google.com"
    ) -> None:
        self.now = now
        """The time stamped on changes; tests move it to order changes."""
        self.calendar_id = calendar_id
        self._version = 0
        self._next_id = 1
        self._events: dict[str, Event] = {}
        self._deleted: dict[str, datetime] = {}
        """When each deleted event was deleted."""
        self._changed_at: dict[str, int] = {}
        self.writes: list[tuple[str, object]] = []
        self.failing_tasks: set[str] = set()
        """Todoist ids whose event writes fail, as if the API errored."""
        self.failing_patch_tasks: set[str] = set()
        """Todoist ids whose event patches fail, while inserts still work."""
        self._token_epoch = 0
        """Tokens from an earlier epoch are rejected, like Google's 410 Gone."""

    def events(self) -> list[Event]:
        return list(self._events.values())

    def user_edits_event(self, event_id: str, **changes: Any) -> None:
        """Change fields of an event in the calendar UI, e.g. `description`."""
        self._store(replace(self._events[event_id], **changes))

    def user_creates_event(self, **fields: Any) -> Event:
        """Create an event in the calendar UI, e.g. `summary`, `start`, `end`."""
        event = Event(id=f"ui{self._next_id}", **fields)
        self._next_id += 1
        return self._store(event)

    def user_deletes_event(self, event_id: str) -> None:
        """Delete an event in the calendar UI."""
        self._delete(event_id)

    def expire_sync_tokens(self) -> None:
        """Make every token issued so far invalid, as Google does at times."""
        self._token_epoch += 1

    # -- CalendarPort --

    def list_changes(self, sync_token: str | None) -> EventChanges | SyncTokenExpired:
        since = -1
        if sync_token is not None:
            epoch, version = sync_token.split(":")
            if int(epoch) != self._token_epoch:
                return SyncTokenExpired()
            since = int(version)
        changed = [e for e in self._events.values() if self._changed_at[e.id or ""] > since]
        # Like Google, deletions show up in incremental listings only.
        deleted = [
            DeletedEvent(id=id, deleted_at=at)
            for id, at in self._deleted.items()
            if sync_token is not None and self._changed_at[id] > since
        ]
        return EventChanges(
            events=changed, deleted=deleted, sync_token=f"{self._token_epoch}:{self._version}"
        )

    def insert_event(self, event: Event) -> Event:
        if event.todoist_id in self.failing_tasks:
            raise CalendarUnavailable(f"insert failed for task {event.todoist_id}")
        self.writes.append(("insert", event))
        stored = replace(event, id=f"evt{self._next_id}")
        self._next_id += 1
        return self._store(stored)

    def patch_event(self, event: Event) -> Event:
        assert event.id in self._events, f"no event {event.id}"
        if event.todoist_id in self.failing_tasks | self.failing_patch_tasks:
            raise CalendarUnavailable(f"patch failed for task {event.todoist_id}")
        self.writes.append(("patch", event))
        return self._store(event)

    def delete_event(self, event_id: str) -> None:
        event = self._events.get(event_id)
        if event is None:
            return
        if event.todoist_id in self.failing_tasks:
            raise CalendarUnavailable(f"delete failed for task {event.todoist_id}")
        self.writes.append(("delete", event_id))
        self._delete(event_id)

    def _delete(self, event_id: str) -> None:
        del self._events[event_id]
        self._version += 1
        self._deleted[event_id] = self.now
        self._changed_at[event_id] = self._version

    def _store(self, event: Event) -> Event:
        assert event.id is not None
        self._version += 1
        stored = replace(event, etag=f'"{self._version}"', updated=self.now)
        self._events[event.id] = stored
        self._changed_at[event.id] = self._version
        return stored
