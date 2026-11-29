import sqlite3
from datetime import UTC, date, datetime

from todoist_gcal_sync import snapshot
from todoist_gcal_sync.domain import Event, HistoryCopy, Task
from todoist_gcal_sync.state import StateStore, Synced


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
    all_day_event = Event(
        summary="Pay rent", start=date(2026, 10, 18), end=date(2026, 10, 19), id="evt2"
    )

    store.record_synced(timed_task, timed_event)
    store.record_synced(all_day_task, all_day_event)

    assert store.synced() == {
        "t1": Synced(timed_task, timed_event),
        "t2": Synced(all_day_task, all_day_event),
    }
    assert type(store.synced()["t2"].event.start) is date


COMPLETED_AT = datetime(2026, 10, 18, 7, 30, tzinfo=UTC)


def test_history_copies_are_stored_with_their_task_occurrence_title_and_completion() -> None:
    store = StateStore.open(":memory:")
    event = Event(
        summary="✓ Water plants",
        start=date(2026, 10, 18),
        end=date(2026, 10, 19),
        todoist_id="t1",
        history_copy=True,
        id="evt9",
    )
    copy = HistoryCopy("t1", "2026-10-18", event, "Water plants", COMPLETED_AT)

    store.record_history_copy(copy)

    assert store.history_copies() == [copy]


def test_history_copies_of_an_older_store_get_their_title_and_completion() -> None:
    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE TABLE history_copies (event_id TEXT PRIMARY KEY, task_id TEXT NOT NULL,"
        " occurrence TEXT NOT NULL, snapshot TEXT NOT NULL, UNIQUE (task_id, occurrence))"
    )
    written = datetime(2026, 10, 18, 7, 31, tzinfo=UTC)
    event = Event(
        summary="✓ Water plants",
        start=date(2026, 10, 18),
        end=date(2026, 10, 19),
        color_id="10",
        todoist_id="t1",
        history_copy=True,
        id="evt9",
        updated=written,
    )
    conn.execute(
        "INSERT INTO history_copies VALUES ('evt9', 't1', '2026-10-18', ?)",
        (snapshot.dumps(event),),
    )
    conn.commit()

    store = StateStore(conn)

    assert store.history_copies() == [
        HistoryCopy("t1", "2026-10-18", event, "Water plants", written)
    ]


def test_history_copies_outlive_the_tasks_live_event() -> None:
    store = StateStore.open(":memory:")
    task = Task("t1", "Water plants", due_date=date(2026, 10, 19))
    store.record_synced(
        task,
        Event(summary="Water plants", start=date(2026, 10, 19), end=date(2026, 10, 20), id="evt1"),
    )
    store.record_history_copy(
        HistoryCopy(
            "t1",
            "2026-10-18",
            Event(
                summary="✓ Water plants",
                start=date(2026, 10, 18),
                end=date(2026, 10, 19),
                history_copy=True,
                id="evt2",
            ),
            "Water plants",
            COMPLETED_AT,
        )
    )

    store.forget_task("t1")

    assert store.synced() == {}
    assert [(c.task_id, c.occurrence) for c in store.history_copies()] == [("t1", "2026-10-18")]


def test_an_older_store_keeps_its_rules_and_has_no_time_zone_until_the_next_commit() -> None:
    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE TABLE rules (id INTEGER PRIMARY KEY CHECK (id = 1), fingerprint TEXT NOT NULL)"
    )
    conn.execute("INSERT INTO rules VALUES (1, 'old rules')")
    conn.commit()

    store = StateStore(conn)

    assert (store.rules_fingerprint(), store.timezone()) == ("old rules", None)
    store.set_sync_tokens("t", "c", rules_fingerprint="new rules", timezone="Asia/Tokyo")
    assert (store.rules_fingerprint(), store.timezone()) == ("new rules", "Asia/Tokyo")
