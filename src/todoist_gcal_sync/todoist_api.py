"""The Todoist adapter: the Todoist port over the Todoist API v1."""

import json
import uuid
from dataclasses import replace
from datetime import UTC, date, datetime
from typing import Any, Self, cast
from urllib.parse import quote
from zoneinfo import ZoneInfo

import requests

from todoist_gcal_sync.domain import Project, RecurringCompletion, Task, TaskChanges
from todoist_gcal_sync.http import ApiError, RequestsTransport, Transport

API = "https://api.todoist.com/api/v1"


class CommandRejected(Exception):
    """Todoist accepted the request but refused a command in it."""

    def __init__(self, command_type: str, status: Any) -> None:
        super().__init__(f"{command_type} was rejected: {status!r}")
        self.error_tag: str | None = (
            cast(dict[str, Any], status).get("error_tag") if isinstance(status, dict) else None
        )


class TodoistAdapter:
    """Floating due times are read and written in the account's time zone,
    as the latest `/sync` reported it: every `fetch_changes` asks for the
    account together with the tasks, so a changed zone is followed from the
    next cycle on. `timezone`, for tests, fixes the zone instead."""

    def __init__(self, transport: Transport, timezone: str | None = None) -> None:
        self._transport = transport
        self._fixed_zone = timezone
        self._user: Any = None

    @classmethod
    def from_token(cls, api_token: str) -> Self:
        session = requests.Session()
        session.headers["Authorization"] = f"Bearer {api_token}"
        return cls(RequestsTransport(session))

    def user_id(self) -> str:
        return str(self._user_resource()["id"])

    def fetch_changes(self, sync_token: str | None) -> TaskChanges:
        body = self._sync(sync_token or "*", ["items", "user", "projects"])
        if "user" in body:
            # Not probed whether Todoist leaves it out when the account
            # didn't change since the token; then the last one still holds.
            self._user = body["user"]
        zone = self._zone()
        return TaskChanges(
            tasks=[_task(item, zone) for item in body["items"]],
            sync_token=body["sync_token"],
            removed_projects=frozenset(
                p["id"] for p in body.get("projects", []) if p["is_deleted"] or p["is_archived"]
            ),
            timezone=str(zone),
        )

    def completed_tasks(self, since: datetime, until: datetime) -> list[Task]:
        zone = self._zone()
        url = f"{API}/tasks/completed/by_completion_date"
        params = {"since": _utc_stamp(since), "until": _utc_stamp(until), "limit": "200"}
        tasks: list[Task] = []
        while True:
            response = self._transport.request("GET", url, params=params)
            if response.status != 200:
                raise ApiError("GET", url, response)
            tasks += [_task(item, zone) for item in response.body["items"]]
            cursor = response.body.get("next_cursor")
            if cursor is None:
                return tasks
            params = {**params, "cursor": cursor}

    def recurring_completions(self, since: datetime) -> list[RecurringCompletion]:
        zone = self._zone()
        url = f"{API}/activities"
        params = {"object_type": "item", "event_type": "completed", "limit": "100"}
        completions: list[RecurringCompletion] = []
        while True:
            response = self._transport.request("GET", url, params=params)
            if response.status != 200:
                raise ApiError("GET", url, response)
            for activity in response.body["results"]:
                # Newest first, so everything after this is older still.
                completed_at = datetime.fromisoformat(activity["event_date"])
                if completed_at < since:
                    return completions
                if activity["extra_data"].get("is_recurring"):
                    completions.append(_recurring_completion(activity, completed_at, zone))
            cursor = response.body.get("next_cursor")
            if cursor is None:
                return completions
            params = {**params, "cursor": cursor}

    def projects(self) -> list[Project]:
        body = self._sync("*", ["projects"])
        return [
            Project(p["id"], p["name"], p.get("parent_id"), is_inbox=p.get("inbox_project", False))
            for p in body["projects"]
            if not p["is_deleted"]
        ]

    def missing_tasks(self, task_ids: list[str]) -> frozenset[str]:
        missing: set[str] = set()
        for task_id in task_ids:
            url = f"{API}/tasks/{quote(task_id, safe='')}"
            response = self._transport.request("GET", url)
            if response.status == 404:
                missing.add(task_id)
            elif response.status != 200:
                raise ApiError("GET", url, response)
        return frozenset(missing)

    def task_titles(self, task_ids: list[str]) -> dict[str, str]:
        titles: dict[str, str] = {}
        for task_id in task_ids:
            url = f"{API}/tasks/{quote(task_id, safe='')}"
            response = self._transport.request("GET", url)
            if response.status == 404:
                continue
            if response.status != 200:
                raise ApiError("GET", url, response)
            titles[task_id] = response.body["content"]
        return titles

    def create_task(self, task: Task, project_id: str) -> Task:
        args: dict[str, Any] = {"content": task.content, "project_id": project_id}
        if task.due_datetime is not None or task.due_date is not None:
            args["due"] = self._due(task)
        if task.duration_minutes is not None:
            args["duration"] = {"amount": task.duration_minutes, "unit": "minute"}
        temp_id = str(uuid.uuid4())
        body = self._commands([{"type": "item_add", "temp_id": temp_id, "args": args}])
        return replace(task, id=body["temp_id_mapping"][temp_id], project_id=project_id)

    def edit_task(self, before: Task, after: Task) -> None:
        args: dict[str, Any] = {"id": before.id}
        if after.content != before.content:
            args["content"] = after.content
        if (after.due_datetime, after.due_date) != (before.due_datetime, before.due_date):
            args["due"] = self._due(after)
        if after.duration_minutes != before.duration_minutes and after.duration_minutes is not None:
            args["duration"] = {"amount": after.duration_minutes, "unit": "minute"}
        if len(args) > 1:
            self._commands([{"type": "item_update", "args": args}])

    def _due(self, task: Task) -> dict[str, Any]:
        """The new due date. Sent without the recurrence string, Todoist
        would turn a recurring task into a one-off. A recurring task sends
        its current rule `string` and `lang` unchanged: rewriting the rule,
        e.g. to carry a new time of day, would mean editing natural-language
        rules, and the calendar can't show the rule anyway."""
        if task.due_datetime is not None:
            local = task.due_datetime.astimezone(self._zone()).replace(tzinfo=None)
            due: dict[str, Any] = {"date": local.isoformat(timespec="seconds")}
        else:
            assert task.due_date is not None
            due = {"date": task.due_date.isoformat()}
        if task.is_recurring and task.due_string is not None:
            due |= {"string": task.due_string, "lang": task.due_lang}
        return due

    def remove_due_date(self, task_id: str) -> None:
        try:
            self._commands([{"type": "item_update", "args": {"id": task_id, "due": None}}])
        except CommandRejected as e:
            if e.error_tag != "ITEM_NOT_FOUND":
                raise

    def close_task(self, task_id: str) -> Task:
        self._commands([{"type": "item_close", "args": {"id": task_id}}])
        url = f"{API}/tasks/{quote(task_id, safe='')}"
        response = self._transport.request("GET", url)
        if response.status != 200:
            raise ApiError("GET", url, response)
        return _task(response.body, self._zone())

    def reopen_task(self, task_id: str) -> None:
        self._commands([{"type": "item_uncomplete", "args": {"id": task_id}}])

    def _commands(self, commands: list[dict[str, Any]]) -> Any:
        """Send sync commands and return the response; raise
        `CommandRejected` if any of them fails."""
        commands = [{**command, "uuid": str(uuid.uuid4())} for command in commands]
        url = f"{API}/sync"
        response = self._transport.request("POST", url, data={"commands": json.dumps(commands)})
        if response.status != 200:
            raise ApiError("POST", url, response)
        statuses = response.body["sync_status"]
        for command in commands:
            status = statuses.get(command["uuid"])
            if status != "ok":
                raise CommandRejected(command["type"], status)
        return response.body

    def _zone(self) -> ZoneInfo:
        return ZoneInfo(self._fixed_zone or self._user_resource()["tz_info"]["timezone"])

    def _user_resource(self) -> Any:
        """The account as last reported, read on its own only when no
        `/sync` reported it yet. Its id never changes: a token always
        authenticates the same account."""
        if self._user is None:
            self._user = self._sync("*", ["user"])["user"]
        return self._user

    def _sync(self, sync_token: str, resource_types: list[str]) -> Any:
        url = f"{API}/sync"
        data = {"sync_token": sync_token, "resource_types": json.dumps(resource_types)}
        response = self._transport.request("POST", url, data=data)
        if response.status != 200:
            raise ApiError("POST", url, response)
        return response.body


def _task(item: Any, zone: ZoneInfo) -> Task:
    return Task(
        id=item["id"],
        content=item["content"],
        due_datetime=_due_datetime(item["due"], zone),
        due_date=_due_date(item["due"]),
        duration_minutes=_duration_minutes(item["duration"]),
        description=item["description"],
        project_id=item["project_id"],
        labels=tuple(item["labels"]),
        parent_id=item["parent_id"],
        updated_at=_timestamp(item["updated_at"]),
        checked=item["checked"],
        completed_at=_timestamp(item["completed_at"]),
        is_recurring=bool(item["due"] and item["due"].get("is_recurring")),
        due_string=item["due"].get("string") if item["due"] else None,
        due_lang=item["due"].get("lang") if item["due"] else None,
        completed_count=item.get("completed_count", 0),
        is_deleted=item["is_deleted"],
    )


def _recurring_completion(
    activity: Any, completed_at: datetime, zone: ZoneInfo
) -> RecurringCompletion:
    """The completed occurrence: a timed one is the exact instant (sent in
    UTC), a date-only one is the date in the account's time zone."""
    extra = activity["extra_data"]
    if extra["has_time"]:
        due = datetime.fromisoformat(extra["completed_due_date"])
        return RecurringCompletion(activity["object_id"], completed_at, due_datetime=due)
    local = datetime.fromisoformat(extra["completed_due_date_local"])
    return RecurringCompletion(activity["object_id"], completed_at, due_date=local.date())


def _due_datetime(due: Any, zone: ZoneInfo) -> datetime | None:
    """The due time, or None for no due date or a date-only one.

    A floating time (no `Z`) is wall-clock time in the account's time zone; a
    time with a fixed time zone comes as UTC with a `Z`.
    """
    if due is None or "T" not in due["date"]:
        return None
    parsed = datetime.fromisoformat(due["date"])
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=zone)


def _due_date(due: Any) -> date | None:
    """The due date of a date-only task, or None for no date or a time."""
    if due is None or "T" in due["date"]:
        return None
    return date.fromisoformat(due["date"])


def _duration_minutes(duration: Any) -> int | None:
    if duration is None:
        return None
    amount: int = duration["amount"]
    match duration["unit"]:
        case "minute":
            return amount
        case "day":
            return amount * 24 * 60
        case unit:
            raise ValueError(f"unknown duration unit {unit!r}")


def _timestamp(value: str | None) -> datetime | None:
    return None if value is None else datetime.fromisoformat(value)


def _utc_stamp(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
