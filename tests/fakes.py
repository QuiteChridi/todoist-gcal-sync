"""In-memory stand-ins for Todoist and Google Calendar.

They behave like the real APIs where the sync engine can tell: they issue
sync tokens and return only what changed since a token, and the calendar
assigns ids, etags and `updated` timestamps on write and reports the sync's
own writes back on the next listing.
"""

from dataclasses import replace
from datetime import datetime

from todoist_gcal_sync.domain import Event, EventChanges, SyncTokenExpired, Task, TaskChanges


class FakeTodoist:
    def __init__(self, now: datetime) -> None:
        self._now = now
        self._version = 0
        self._tasks: dict[str, Task] = {}
        self._changed_at: dict[str, int] = {}

    # -- what the user does in Todoist --

    def add_task(
        self,
        id: str,
        content: str,
        due_datetime: datetime | None = None,
        duration_minutes: int | None = None,
    ) -> Task:
        task = Task(
            id=id,
            content=content,
            due_datetime=due_datetime,
            duration_minutes=duration_minutes,
            updated_at=self._now,
        )
        self._store(task)
        return task

    def tasks(self) -> list[Task]:
        return list(self._tasks.values())

    # -- TodoistPort --

    def fetch_changes(self, sync_token: str | None) -> TaskChanges:
        since = -1 if sync_token is None else int(sync_token)
        changed = [t for t in self._tasks.values() if self._changed_at[t.id] > since]
        return TaskChanges(tasks=changed, sync_token=str(self._version))

    def _store(self, task: Task) -> None:
        self._version += 1
        self._tasks[task.id] = task
        self._changed_at[task.id] = self._version


class CalendarUnavailable(Exception):
    pass


class FakeCalendar:
    def __init__(self, now: datetime) -> None:
        self._now = now
        self._version = 0
        self._next_id = 1
        self._events: dict[str, Event] = {}
        self._changed_at: dict[str, int] = {}
        self.writes: list[object] = []
        self.failing_inserts: set[str] = set()
        """Todoist ids whose event insert fails, as if the API errored."""
        self._token_epoch = 0
        """Tokens from an earlier epoch are rejected, like Google's 410 Gone."""

    def events(self) -> list[Event]:
        return list(self._events.values())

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
        return EventChanges(events=changed, sync_token=f"{self._token_epoch}:{self._version}")

    def insert_event(self, event: Event) -> Event:
        if event.todoist_id in self.failing_inserts:
            raise CalendarUnavailable(f"insert failed for task {event.todoist_id}")
        self.writes.append(("insert", event))
        stored = replace(event, id=f"evt{self._next_id}")
        self._next_id += 1
        return self._store(stored)

    def _store(self, event: Event) -> Event:
        assert event.id is not None
        self._version += 1
        stored = replace(event, etag=f'"{self._version}"', updated=self._now)
        self._events[event.id] = stored
        self._changed_at[event.id] = self._version
        return stored
