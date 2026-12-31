"""The interfaces the sync engine uses to reach Todoist and Google Calendar."""

from datetime import datetime
from typing import Protocol

from todoist_gcal_sync.domain import (
    Event,
    EventChanges,
    Project,
    RecurringCompletion,
    SyncTokenExpired,
    Task,
    TaskChanges,
)


class TodoistPort(Protocol):
    def user_id(self) -> str:
        """The id of the account the token authenticates. A method, unlike
        the calendar's id: the token alone doesn't tell, Todoist does."""
        ...

    def fetch_changes(self, sync_token: str | None) -> TaskChanges:
        """Tasks changed since `sync_token`, or every task when it is None."""
        ...

    def completed_tasks(self, since: datetime, until: datetime) -> list[Task]:
        """Tasks completed between `since` and `until`. Occurrences of
        recurring tasks that were completed are not listed."""
        ...

    def recurring_completions(self, since: datetime) -> list[RecurringCompletion]:
        """Occurrences of recurring tasks completed since `since`, from the
        activity log."""
        ...

    def projects(self) -> list[Project]:
        """Every project."""
        ...

    def missing_tasks(self, task_ids: list[str]) -> frozenset[str]:
        """The given tasks that are gone: deleted, also along with their
        project. A completed task, or one in an archived project, is not
        gone."""
        ...

    def task_titles(self, task_ids: list[str]) -> dict[str, str]:
        """The titles of the given open tasks, by id; tasks that are gone
        are left out."""
        ...

    def create_task(self, task: Task, project_id: str) -> Task:
        """Add `task` to the project `project_id`, whatever its `id` and
        `project_id` say, and return it as stored, with its id."""
        ...

    def edit_task(self, before: Task, after: Task) -> None:
        """Change the task from `before` to `after`: title, due date or
        time, and duration, whichever differ. A recurring task keeps its
        recurrence when `after` carries the `due_string` and `due_lang` of
        `before`."""
        ...

    def remove_due_date(self, task_id: str) -> None:
        """Make the task undated; the task itself is kept. A task that is
        already gone counts as undated."""
        ...

    def close_task(self, task_id: str) -> Task:
        """Complete the task and return it as Todoist now stores it.
        Completing a recurring task completes its current occurrence and
        moves it to the next."""
        ...

    def reopen_task(self, task_id: str) -> None:
        """Uncomplete the task."""
        ...


class CalendarPort(Protocol):
    @property
    def calendar_id(self) -> str:
        """The id of the calendar the port reads and writes."""
        ...

    def list_changes(self, sync_token: str | None) -> EventChanges | SyncTokenExpired:
        """Events changed since `sync_token`, or every event when it is None.

        Deleted events are only reported for a given token.

        Returns `SyncTokenExpired` when the calendar rejects a given token.
        """
        ...

    def insert_event(self, event: Event) -> Event:
        """Insert `event` and return it as stored, with id, etag and updated set."""
        ...

    def patch_event(self, event: Event) -> Event:
        """Overwrite the stored event `event.id` with `event`'s fields and
        return it as stored."""
        ...

    def delete_event(self, event_id: str) -> None:
        """Delete the event. An event that is already gone counts as deleted."""
        ...
