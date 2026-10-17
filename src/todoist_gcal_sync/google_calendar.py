"""The Calendar adapter: the Calendar port over the Google Calendar API v3."""

from datetime import datetime
from pathlib import Path
from typing import Any, Self
from urllib.parse import quote

from google.auth.transport.requests import AuthorizedSession
from google.oauth2 import service_account

from todoist_gcal_sync.domain import Event, EventChanges, SyncTokenExpired
from todoist_gcal_sync.http import ApiError, RequestsTransport, Transport

API = "https://www.googleapis.com/calendar/v3"
SCOPE = "https://www.googleapis.com/auth/calendar.events"


class GoogleCalendarAdapter:
    def __init__(self, transport: Transport, calendar_id: str) -> None:
        self._transport = transport
        self._events_url = f"{API}/calendars/{quote(calendar_id, safe='')}/events"

    @classmethod
    def from_service_account_file(cls, key_file: Path, calendar_id: str) -> Self:
        """Authenticate as the service account the calendar is shared with."""
        credentials = service_account.Credentials.from_service_account_file(  # pyright: ignore[reportUnknownMemberType]
            str(key_file), scopes=[SCOPE]
        )
        return cls(RequestsTransport(AuthorizedSession(credentials)), calendar_id)

    def list_changes(self, sync_token: str | None) -> EventChanges | SyncTokenExpired:
        events: list[Event] = []
        page_token: str | None = None
        while True:
            params = {"maxResults": "2500"}
            if sync_token is not None:
                params["syncToken"] = sync_token
            if page_token is not None:
                params["pageToken"] = page_token
            response = self._transport.request("GET", self._events_url, params=params)
            if response.status == 410:
                return SyncTokenExpired()
            if response.status != 200:
                raise ApiError("GET", self._events_url, response)
            page = response.body
            events.extend(_event(item) for item in page.get("items", []) if _representable(item))
            page_token = page.get("nextPageToken")
            if page_token is None:
                return EventChanges(events=events, sync_token=page["nextSyncToken"])

    def insert_event(self, event: Event) -> Event:
        response = self._transport.request("POST", self._events_url, json=_resource(event))
        if response.status != 200:
            raise ApiError("POST", self._events_url, response)
        return _event(response.body)


def _resource(event: Event) -> dict[str, Any]:
    resource: dict[str, Any] = {
        "summary": event.summary,
        "start": {"dateTime": event.start.isoformat()},
        "end": {"dateTime": event.end.isoformat()},
    }
    if event.todoist_id is not None:
        resource["extendedProperties"] = {"private": {"todoistId": event.todoist_id}}
    return resource


def _representable(resource: Any) -> bool:
    """Whether the domain has a way to express this event yet.

    Deleted events (`status: cancelled`, which carry little more than an id)
    and all-day events are left out until the rules that need them arrive.
    """
    return resource.get("status") != "cancelled" and "dateTime" in resource["start"]


def _event(resource: Any) -> Event:
    return Event(
        summary=resource.get("summary", ""),
        start=datetime.fromisoformat(resource["start"]["dateTime"]),
        end=datetime.fromisoformat(resource["end"]["dateTime"]),
        todoist_id=resource.get("extendedProperties", {}).get("private", {}).get("todoistId"),
        id=resource["id"],
        etag=resource["etag"],
        updated=datetime.fromisoformat(resource["updated"]),
    )
