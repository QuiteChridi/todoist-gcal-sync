from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest

from fake_transport import FakeTransport
from todoist_gcal_sync.domain import Event, EventChanges, SyncTokenExpired
from todoist_gcal_sync.google_calendar import GoogleCalendarAdapter
from todoist_gcal_sync.http import ApiError

CALENDAR_ID = "abc123@group.calendar.google.com"
EVENTS_URL = "https://www.googleapis.com/calendar/v3/calendars/abc123%40group.calendar.google.com/events"
VIENNA_SUMMER = timezone(timedelta(hours=2))


def google_event(**fields: Any) -> dict[str, Any]:
    """A hand-written Google Calendar event resource, as the API returns it."""
    base: dict[str, Any] = {
        "kind": "calendar#event",
        "etag": '"3456789012345678"',
        "id": "evt1",
        "status": "confirmed",
        "htmlLink": "https://www.google.com/calendar/event?eid=ZXZ0MQ",
        "created": "2026-10-17T08:00:00.000Z",
        "updated": "2026-10-17T08:00:01.250Z",
        "summary": "Write report",
        "creator": {"email": "sync@project.iam.gserviceaccount.com"},
        "organizer": {"email": CALENDAR_ID, "displayName": "Todoist", "self": True},
        "start": {"dateTime": "2026-10-18T09:00:00+02:00", "timeZone": "Europe/Vienna"},
        "end": {"dateTime": "2026-10-18T09:30:00+02:00", "timeZone": "Europe/Vienna"},
        "iCalUID": "evt1@google.com",
        "sequence": 0,
        "extendedProperties": {"private": {"todoistId": "t1"}},
        "reminders": {"useDefault": True},
        "eventType": "default",
    }
    return base | fields


def test_insert_sends_the_event_and_returns_it_as_stored() -> None:
    transport = FakeTransport()
    transport.respond(google_event())
    adapter = GoogleCalendarAdapter(transport, CALENDAR_ID)

    stored = adapter.insert_event(
        Event(
            summary="Write report",
            start=datetime(2026, 10, 18, 7, 0, tzinfo=UTC),
            end=datetime(2026, 10, 18, 7, 30, tzinfo=UTC),
            todoist_id="t1",
        )
    )

    [request] = transport.requests
    assert request.method == "POST"
    assert request.url == EVENTS_URL
    assert request.json == {
        "summary": "Write report",
        "start": {"dateTime": "2026-10-18T07:00:00+00:00"},
        "end": {"dateTime": "2026-10-18T07:30:00+00:00"},
        "extendedProperties": {"private": {"todoistId": "t1"}},
    }
    assert stored == Event(
        summary="Write report",
        start=datetime(2026, 10, 18, 9, 0, tzinfo=VIENNA_SUMMER),
        end=datetime(2026, 10, 18, 9, 30, tzinfo=VIENNA_SUMMER),
        todoist_id="t1",
        id="evt1",
        etag='"3456789012345678"',
        updated=datetime(2026, 10, 17, 8, 0, 1, 250000, tzinfo=UTC),
    )


def events_page(items: list[dict[str, Any]], **tokens: str) -> dict[str, Any]:
    return {
        "kind": "calendar#events",
        "etag": '"p1"',
        "summary": "Todoist",
        "updated": "2026-10-17T08:00:01.250Z",
        "timeZone": "Europe/Vienna",
        "accessRole": "writer",
        "defaultReminders": [{"method": "popup", "minutes": 10}],
        "items": items,
    } | tokens


def test_incremental_listing_follows_pages_and_returns_the_next_sync_token() -> None:
    transport = FakeTransport()
    transport.respond(events_page([google_event(id="evt1")], nextPageToken="page-2"))
    transport.respond(events_page([google_event(id="evt2")], nextSyncToken="sync-2"))
    adapter = GoogleCalendarAdapter(transport, CALENDAR_ID)

    changes = adapter.list_changes("sync-1")

    assert isinstance(changes, EventChanges)
    assert changes.sync_token == "sync-2"
    assert [e.id for e in changes.events] == ["evt1", "evt2"]
    first, second = transport.requests
    assert (first.method, first.url) == ("GET", EVENTS_URL)
    assert first.params is not None and first.params["syncToken"] == "sync-1"
    assert "pageToken" not in first.params
    assert second.params is not None and second.params["syncToken"] == "sync-1"
    assert second.params["pageToken"] == "page-2"


def test_full_listing_sends_no_sync_token() -> None:
    transport = FakeTransport()
    transport.respond(events_page([google_event()], nextSyncToken="sync-1"))

    changes = GoogleCalendarAdapter(transport, CALENDAR_ID).list_changes(None)

    assert isinstance(changes, EventChanges)
    [request] = transport.requests
    assert request.params is not None and "syncToken" not in request.params
    assert changes.sync_token == "sync-1"


def test_gone_sync_token_is_reported_as_expired() -> None:
    transport = FakeTransport()
    transport.respond(
        {"error": {"code": 410, "message": "Sync token is no longer valid, a full sync is required."}},
        status=410,
    )

    changes = GoogleCalendarAdapter(transport, CALENDAR_ID).list_changes("old")

    assert changes == SyncTokenExpired()


def test_gone_on_a_later_page_is_reported_as_expired() -> None:
    transport = FakeTransport()
    transport.respond(events_page([google_event()], nextPageToken="page-2"))
    transport.respond({"error": {"code": 410, "message": "Gone"}}, status=410)

    changes = GoogleCalendarAdapter(transport, CALENDAR_ID).list_changes("old")

    assert changes == SyncTokenExpired()


def test_other_errors_raise() -> None:
    transport = FakeTransport()
    transport.respond({"error": {"code": 403, "message": "Forbidden"}}, status=403)

    with pytest.raises(ApiError, match="403"):
        GoogleCalendarAdapter(transport, CALENDAR_ID).list_changes("tok")


def test_cancelled_and_all_day_events_are_not_reported_yet() -> None:
    transport = FakeTransport()
    cancelled = {"kind": "calendar#event", "etag": '"9"', "id": "evt-gone", "status": "cancelled"}
    all_day = google_event(id="evt-day", start={"date": "2026-10-18"}, end={"date": "2026-10-19"})
    transport.respond(events_page([cancelled, all_day, google_event(id="evt1")], nextSyncToken="s"))

    changes = GoogleCalendarAdapter(transport, CALENDAR_ID).list_changes("tok")

    assert isinstance(changes, EventChanges)
    assert [e.id for e in changes.events] == ["evt1"]


def test_event_without_title_or_todoist_id_is_translated() -> None:
    transport = FakeTransport()
    bare = google_event()
    del bare["summary"], bare["extendedProperties"]
    transport.respond(events_page([bare], nextSyncToken="s"))

    changes = GoogleCalendarAdapter(transport, CALENDAR_ID).list_changes("tok")

    assert isinstance(changes, EventChanges)
    [event] = changes.events
    assert event.summary == ""
    assert event.todoist_id is None
