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

