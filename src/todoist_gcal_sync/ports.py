"""The interfaces the sync engine uses to reach Todoist and Google Calendar."""

from typing import Protocol

from todoist_gcal_sync.domain import Event, EventChanges, TaskChanges


class TodoistPort(Protocol):
    def fetch_changes(self, sync_token: str | None) -> TaskChanges:
        """Tasks changed since `sync_token`, or every task when it is None."""
        ...


class CalendarPort(Protocol):
    def list_changes(self, sync_token: str | None) -> EventChanges:
        """Events changed since `sync_token`, or every event when it is None."""
        ...

    def insert_event(self, event: Event) -> Event:
        """Insert `event` and return it as stored, with id, etag and updated set."""
        ...
