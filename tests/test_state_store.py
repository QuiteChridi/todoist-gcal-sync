import json
import sqlite3
from datetime import UTC, date, datetime

from todoist_gcal_sync.domain import Event, Task
from todoist_gcal_sync.state import StateStore


def test_snapshots_come_back_as_they_were_recorded() -> None:
    store = StateStore.open(":memory:")
    timed_task = Task(
        "t1",
        "Write report",
        due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=UTC),
        duration_minutes=30,
        updated_at=datetime(2026, 10, 17, 8, 0, tzinfo=UTC),
    )
    timed_event = Event(
        summary="Write report",
        start=datetime(2026, 10, 18, 9, 0, tzinfo=UTC),
        end=datetime(2026, 10, 18, 9, 30, tzinfo=UTC),
        todoist_id="t1",
        id="evt1",
        etag='"1"',
        updated=datetime(2026, 10, 17, 8, 0, 1, tzinfo=UTC),
    )
    all_day_task = Task("t2", "Pay rent", due_date=date(2026, 10, 18))
    all_day_event = Event(summary="Pay rent", start=date(2026, 10, 18), end=date(2026, 10, 19), id="evt2")

    store.record_synced(timed_task, timed_event)
    store.record_synced(all_day_task, all_day_event)

    assert store.synced_task("t1") == timed_task
    assert store.synced_event("t1") == timed_event
    assert store.synced_task("t2") == all_day_task
    synced_all_day = store.synced_event("t2")
    assert synced_all_day == all_day_event
    assert synced_all_day is not None and type(synced_all_day.start) is date


def test_snapshots_saved_before_dates_were_tagged_are_read_back() -> None:
    conn = sqlite3.connect(":memory:")
    StateStore(conn)
    conn.execute("PRAGMA user_version = 0")
    old_task = {
        "id": "t1",
        "content": "Pay rent",
        "due_datetime": None,
        "duration_minutes": None,
        "updated_at": "2026-10-17T08:00:00+00:00",
    }
    old_event = {
        "summary": "Pay rent",
        "start": "2026-10-18",
        "end": "2026-10-19",
        "todoist_id": "t1",
        "id": "evt1",
        "etag": '"1"',
        "updated": "2026-10-17T08:00:01+00:00",
    }
    with conn:
        conn.execute("INSERT INTO mappings VALUES ('t1', 'evt1')")
        conn.execute("INSERT INTO task_snapshots VALUES ('t1', ?)", (json.dumps(old_task),))
        conn.execute("INSERT INTO event_snapshots VALUES ('evt1', ?)", (json.dumps(old_event),))

    store = StateStore(conn)

    assert store.synced_task("t1") == Task(
        "t1", "Pay rent", updated_at=datetime(2026, 10, 17, 8, 0, tzinfo=UTC)
    )
    assert store.synced_event("t1") == Event(
        summary="Pay rent",
        start=date(2026, 10, 18),
        end=date(2026, 10, 19),
        todoist_id="t1",
        id="evt1",
        etag='"1"',
        updated=datetime(2026, 10, 17, 8, 0, 1, tzinfo=UTC),
    )
