from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any

import pytest

from fake_transport import FakeTransport
from todoist_gcal_sync.domain import DeletedEvent, Event, EventChanges, SyncTokenExpired
from todoist_gcal_sync.google_calendar import GoogleCalendarAdapter
from todoist_gcal_sync.http import ApiError

CALENDAR_ID = "abc123@group.calendar.google.com"
EVENTS_URL = (
    "https://www.googleapis.com/calendar/v3/calendars/abc123%40group.calendar.google.com/events"
)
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
        "description": "",
        "reminders": {"useDefault": True},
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
        {
            "error": {
                "code": 410,
                "message": "Sync token is no longer valid, a full sync is required.",
            }
        },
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


def test_cancelled_events_are_reported_as_deleted() -> None:
    transport = FakeTransport()
    cancelled = google_event(id="evt-gone", status="cancelled", updated="2026-10-17T09:30:00.000Z")
    transport.respond(events_page([cancelled, google_event(id="evt1")], nextSyncToken="s"))

    changes = GoogleCalendarAdapter(transport, CALENDAR_ID).list_changes("tok")

    assert isinstance(changes, EventChanges)
    assert [e.id for e in changes.events] == ["evt1"]
    assert changes.deleted == [
        DeletedEvent(id="evt-gone", deleted_at=datetime(2026, 10, 17, 9, 30, tzinfo=UTC))
    ]


def test_cancelled_event_with_only_an_id_has_no_deletion_time() -> None:
    transport = FakeTransport()
    cancelled = {"kind": "calendar#event", "etag": '"9"', "id": "evt-gone", "status": "cancelled"}
    transport.respond(events_page([cancelled], nextSyncToken="s"))

    changes = GoogleCalendarAdapter(transport, CALENDAR_ID).list_changes("tok")

    assert isinstance(changes, EventChanges)
    assert changes.deleted == [DeletedEvent(id="evt-gone", deleted_at=None)]


def test_all_day_events_are_listed_with_dates() -> None:
    transport = FakeTransport()
    all_day = google_event(id="evt-day", start={"date": "2026-10-18"}, end={"date": "2026-10-19"})
    transport.respond(events_page([all_day], nextSyncToken="s"))

    changes = GoogleCalendarAdapter(transport, CALENDAR_ID).list_changes("tok")

    assert isinstance(changes, EventChanges)
    [event] = changes.events
    assert (event.start, event.end) == (date(2026, 10, 18), date(2026, 10, 19))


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


def test_insert_all_day_event_sends_dates() -> None:
    transport = FakeTransport()
    transport.respond(google_event(start={"date": "2026-10-18"}, end={"date": "2026-10-19"}))

    stored = GoogleCalendarAdapter(transport, CALENDAR_ID).insert_event(
        Event(summary="Pay rent", start=date(2026, 10, 18), end=date(2026, 10, 19), todoist_id="t1")
    )

    [request] = transport.requests
    assert request.json is not None
    assert request.json["start"] == {"date": "2026-10-18"}
    assert request.json["end"] == {"date": "2026-10-19"}
    assert (stored.start, stored.end) == (date(2026, 10, 18), date(2026, 10, 19))


def test_patch_sends_the_fields_to_the_event_and_returns_it_as_stored() -> None:
    transport = FakeTransport()
    transport.respond(google_event(summary="Write final report", etag='"4"'))
    adapter = GoogleCalendarAdapter(transport, CALENDAR_ID)

    stored = adapter.patch_event(
        Event(
            summary="Write final report",
            start=datetime(2026, 10, 18, 7, 0, tzinfo=UTC),
            end=datetime(2026, 10, 18, 7, 30, tzinfo=UTC),
            todoist_id="t1",
            id="evt1",
        )
    )

    [request] = transport.requests
    assert request.method == "PATCH"
    assert request.url == f"{EVENTS_URL}/evt1"
    # The unused start/end form is cleared, so a patch can switch an event
    # between all-day and timed.
    assert request.json == {
        "summary": "Write final report",
        "start": {"dateTime": "2026-10-18T07:00:00+00:00", "date": None},
        "end": {"dateTime": "2026-10-18T07:30:00+00:00", "date": None},
        "description": "",
        "reminders": {"useDefault": True},
        "colorId": None,
        "extendedProperties": {"private": {"todoistId": "t1"}},
    }
    assert stored.summary == "Write final report"
    assert stored.etag == '"4"'


def test_patch_to_all_day_clears_the_times() -> None:
    transport = FakeTransport()
    transport.respond(google_event(start={"date": "2026-10-18"}, end={"date": "2026-10-19"}))

    GoogleCalendarAdapter(transport, CALENDAR_ID).patch_event(
        Event(summary="Write report", start=date(2026, 10, 18), end=date(2026, 10, 19), id="evt1")
    )

    [request] = transport.requests
    assert request.json is not None
    assert request.json["start"] == {"date": "2026-10-18", "dateTime": None}
    assert request.json["end"] == {"date": "2026-10-19", "dateTime": None}


def test_patch_error_raises() -> None:
    transport = FakeTransport()
    transport.respond({"error": {"code": 404, "message": "Not Found"}}, status=404)

    with pytest.raises(ApiError, match="404"):
        GoogleCalendarAdapter(transport, CALENDAR_ID).patch_event(
            Event(summary="x", start=date(2026, 10, 18), end=date(2026, 10, 19), id="evt1")
        )


def test_delete_sends_delete_for_the_event() -> None:
    transport = FakeTransport()
    transport.respond(None, status=204)

    GoogleCalendarAdapter(transport, CALENDAR_ID).delete_event("evt/1")

    [request] = transport.requests
    assert (request.method, request.url) == ("DELETE", f"{EVENTS_URL}/evt%2F1")


@pytest.mark.parametrize("status", [404, 410])
def test_deleting_an_event_that_is_already_gone_succeeds(status: int) -> None:
    transport = FakeTransport()
    transport.respond({"error": {"code": status, "message": "Gone"}}, status=status)

    GoogleCalendarAdapter(transport, CALENDAR_ID).delete_event("evt1")


def test_delete_error_raises() -> None:
    transport = FakeTransport()
    transport.respond({"error": {"code": 403, "message": "Forbidden"}}, status=403)

    with pytest.raises(ApiError, match="403"):
        GoogleCalendarAdapter(transport, CALENDAR_ID).delete_event("evt1")


def test_description_and_no_reminders_are_sent_and_read_back() -> None:
    transport = FakeTransport()
    # Google leaves out an empty `overrides` list.
    transport.respond(google_event(description="Project: Inbox", reminders={"useDefault": False}))

    stored = GoogleCalendarAdapter(transport, CALENDAR_ID).insert_event(
        Event(
            summary="Write report",
            start=date(2026, 10, 18),
            end=date(2026, 10, 19),
            description="Project: Inbox",
            default_reminders=False,
        )
    )

    [request] = transport.requests
    assert request.json is not None
    assert request.json["description"] == "Project: Inbox"
    assert request.json["reminders"] == {"useDefault": False, "overrides": []}
    assert stored.description == "Project: Inbox"
    assert not stored.default_reminders


def test_event_without_description_or_reminders_is_translated() -> None:
    transport = FakeTransport()
    bare = google_event()
    del bare["reminders"]
    transport.respond(events_page([bare], nextSyncToken="s"))

    changes = GoogleCalendarAdapter(transport, CALENDAR_ID).list_changes("tok")

    assert isinstance(changes, EventChanges)
    [event] = changes.events
    assert event.description == ""
    assert event.default_reminders


def test_color_is_sent_and_read_back() -> None:
    transport = FakeTransport()
    transport.respond(google_event(colorId="10"))

    stored = GoogleCalendarAdapter(transport, CALENDAR_ID).insert_event(
        Event(
            summary="✓ Write report",
            start=date(2026, 10, 18),
            end=date(2026, 10, 19),
            color_id="10",
        )
    )

    [request] = transport.requests
    assert request.json is not None
    assert request.json["colorId"] == "10"
    assert stored.color_id == "10"


def test_event_without_color_is_inserted_without_one_and_read_with_none() -> None:
    transport = FakeTransport()
    transport.respond(google_event())

    stored = GoogleCalendarAdapter(transport, CALENDAR_ID).insert_event(
        Event(summary="Write report", start=date(2026, 10, 18), end=date(2026, 10, 19))
    )

    [request] = transport.requests
    assert request.json is not None
    assert "colorId" not in request.json
    assert stored.color_id is None


def test_patching_to_no_color_clears_the_stored_color() -> None:
    transport = FakeTransport()
    transport.respond(google_event())

    GoogleCalendarAdapter(transport, CALENDAR_ID).patch_event(
        Event(summary="Write report", start=date(2026, 10, 18), end=date(2026, 10, 19), id="evt1")
    )

    [request] = transport.requests
    assert request.json is not None
    assert request.json["colorId"] is None


def test_history_copy_is_marked_in_the_private_properties_and_read_back() -> None:
    transport = FakeTransport()
    transport.respond(
        google_event(extendedProperties={"private": {"todoistId": "t1", "historyCopy": "true"}})
    )

    stored = GoogleCalendarAdapter(transport, CALENDAR_ID).insert_event(
        Event(
            summary="✓ Write report",
            start=date(2026, 10, 18),
            end=date(2026, 10, 19),
            todoist_id="t1",
            history_copy=True,
        )
    )

    [request] = transport.requests
    assert request.json is not None
    assert request.json["extendedProperties"] == {
        "private": {"todoistId": "t1", "historyCopy": "true"}
    }
    assert stored.history_copy


def test_live_event_carries_no_history_copy_mark() -> None:
    transport = FakeTransport()
    transport.respond(google_event())

    stored = GoogleCalendarAdapter(transport, CALENDAR_ID).insert_event(
        Event(
            summary="Write report",
            start=date(2026, 10, 18),
            end=date(2026, 10, 19),
            todoist_id="t1",
        )
    )

    [request] = transport.requests
    assert request.json is not None
    assert request.json["extendedProperties"] == {"private": {"todoistId": "t1"}}
    assert not stored.history_copy
