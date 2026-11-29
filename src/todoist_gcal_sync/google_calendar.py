"""The Calendar adapter: the Calendar port over the Google Calendar API v3."""

from datetime import date, datetime
from pathlib import Path
from typing import Any, Self
from urllib.parse import quote

from google.auth.transport.requests import AuthorizedSession
from google.oauth2 import service_account

from todoist_gcal_sync.domain import DeletedEvent, Event, EventChanges, SyncTokenExpired
from todoist_gcal_sync.http import ApiError, RequestsTransport, Transport

API = "https://www.googleapis.com/calendar/v3"
SCOPE = "https://www.googleapis.com/auth/calendar.events"


class GoogleCalendarAdapter:
    def __init__(self, transport: Transport, calendar_id: str) -> None:
        self._transport = transport
        self.calendar_id = calendar_id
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
        deleted: list[DeletedEvent] = []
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
            for item in page.get("items", []):
                if item.get("status") == "cancelled":
                    deleted.append(_deleted_event(item))
                else:
                    events.append(_event(item))
            page_token = page.get("nextPageToken")
            if page_token is None:
                return EventChanges(
                    events=events, deleted=deleted, sync_token=page["nextSyncToken"]
                )

    def insert_event(self, event: Event) -> Event:
        response = self._transport.request("POST", self._events_url, json=_resource(event))
        if response.status != 200:
            raise ApiError("POST", self._events_url, response)
        return _event(response.body)

    def patch_event(self, event: Event) -> Event:
        assert event.id is not None
        url = self._event_url(event.id)
        response = self._transport.request(
            "PATCH", url, json=_resource(event, clear_other_form=True)
        )
        if response.status != 200:
            raise ApiError("PATCH", url, response)
        return _event(response.body)

    def delete_event(self, event_id: str) -> None:
        url = self._event_url(event_id)
        response = self._transport.request("DELETE", url)
        # 410 Gone (deleted earlier) and 404 both mean it's already gone,
        # e.g. when retrying a cycle that failed after the delete.
        if response.status not in (204, 404, 410):
            raise ApiError("DELETE", url, response)

    def _event_url(self, event_id: str) -> str:
        return f"{self._events_url}/{quote(event_id, safe='')}"


def _resource(event: Event, clear_other_form: bool = False) -> dict[str, Any]:
    """The event as an API resource. With `clear_other_form` (a patch), the
    unused one of `date`/`dateTime` is sent as null, so a patch can switch an
    event between all-day and timed, and no color is sent as a null `colorId`,
    so a patch can take the color away."""
    resource: dict[str, Any] = {
        "summary": event.summary,
        "start": _when(event.start, clear_other_form),
        "end": _when(event.end, clear_other_form),
        "description": event.description,
        "reminders": {"useDefault": True}
        if event.default_reminders
        else {"useDefault": False, "overrides": []},
    }
    if event.color_id is not None or clear_other_form:
        resource["colorId"] = event.color_id
    if event.todoist_id is not None:
        private = {"todoistId": event.todoist_id}
        if event.history_copy:
            private["historyCopy"] = "true"
        resource["extendedProperties"] = {"private": private}
    return resource


def _when(value: datetime | date, clear_other_form: bool) -> dict[str, str | None]:
    if isinstance(value, datetime):
        when: dict[str, str | None] = {"dateTime": value.isoformat()}
        other = "date"
    else:
        when = {"date": value.isoformat()}
        other = "dateTime"
    if clear_other_form:
        when[other] = None
    return when


def _deleted_event(resource: Any) -> DeletedEvent:
    """A cancelled event. Google may send little more than its id."""
    updated = resource.get("updated")
    return DeletedEvent(
        id=resource["id"], deleted_at=None if updated is None else datetime.fromisoformat(updated)
    )


def _parse_when(when: Any) -> datetime | date:
    if "dateTime" in when:
        return datetime.fromisoformat(when["dateTime"])
    return date.fromisoformat(when["date"])


def _private(resource: Any) -> dict[str, str]:
    return resource.get("extendedProperties", {}).get("private", {})


def _event(resource: Any) -> Event:
    return Event(
        summary=resource.get("summary", ""),
        start=_parse_when(resource["start"]),
        end=_parse_when(resource["end"]),
        # Google leaves out an empty description.
        description=resource.get("description", ""),
        default_reminders=resource.get("reminders", {}).get("useDefault", True),
        color_id=resource.get("colorId"),
        todoist_id=_private(resource).get("todoistId"),
        history_copy=_private(resource).get("historyCopy") == "true",
        id=resource["id"],
        etag=resource["etag"],
        updated=datetime.fromisoformat(resource["updated"]),
    )
