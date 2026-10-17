"""The Todoist adapter: the Todoist port over the Todoist API v1."""

import json
from datetime import datetime
from typing import Any, Self
from zoneinfo import ZoneInfo

import requests

from todoist_gcal_sync.domain import Task, TaskChanges
from todoist_gcal_sync.http import ApiError, RequestsTransport, Transport

API = "https://api.todoist.com/api/v1"


class TodoistAdapter:
    """Floating due times are read in `timezone`; when it isn't given, the
    account's time zone is looked up on first use."""

    def __init__(self, transport: Transport, timezone: str | None = None) -> None:
        self._transport = transport
        self._zone_info = None if timezone is None else ZoneInfo(timezone)

    @classmethod
    def from_token(cls, api_token: str) -> Self:
        session = requests.Session()
        session.headers["Authorization"] = f"Bearer {api_token}"
        return cls(RequestsTransport(session))

    def fetch_changes(self, sync_token: str | None) -> TaskChanges:
        zone = self._zone()
        body = self._sync(sync_token or "*", ["items"])
        return TaskChanges(
            tasks=[_task(item, zone) for item in body["items"]],
            sync_token=body["sync_token"],
        )

    def _zone(self) -> ZoneInfo:
        if self._zone_info is None:
            body = self._sync("*", ["user"])
            self._zone_info = ZoneInfo(body["user"]["tz_info"]["timezone"])
        return self._zone_info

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
        duration_minutes=_duration_minutes(item["duration"]),
        updated_at=_timestamp(item["updated_at"]),
    )


def _due_datetime(due: Any, zone: ZoneInfo) -> datetime | None:
    """The due time, or None for no due date or a date-only one.

    A floating time (no `Z`) is wall-clock time in the account's time zone; a
    time with a fixed time zone comes as UTC with a `Z`.
    """
    if due is None or "T" not in due["date"]:
        return None
    parsed = datetime.fromisoformat(due["date"])
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=zone)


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
