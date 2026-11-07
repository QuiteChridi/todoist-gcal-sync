from dataclasses import replace
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from todoist_gcal_sync.config import Config
from todoist_gcal_sync.domain import Task
from todoist_gcal_sync.event_content import EventContent, Names

CONTENT = EventContent(Config(default_duration_minutes=60), Names(projects={"p1": "Work"}))
TASK = Task(
    id="t1",
    content="Write report",
    due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=UTC),
    project_id="p1",
)


def test_a_tasks_own_event_read_back_as_an_edit_changes_nothing() -> None:
    synced = CONTENT.live_event(TASK, id="e1")
    # The calendar lists it back in the calendar's zone, with what it assigns.
    vienna = ZoneInfo("Europe/Vienna")
    listed = replace(
        synced,
        start=datetime(2026, 10, 18, 11, 0, tzinfo=vienna),
        end=datetime(2026, 10, 18, 12, 0, tzinfo=vienna),
        etag='"1"',
        updated=datetime(2026, 10, 17, 8, 0, tzinfo=UTC),
    )

    assert CONTENT.task_after_edit(TASK, listed, synced) is None
    assert not CONTENT.needs_patch(CONTENT.live_event(TASK), listed)


def test_a_task_moved_from_its_event_reads_back_unchanged_after_its_patch() -> None:
    synced = CONTENT.live_event(TASK)
    moved = replace(
        synced,
        start=datetime(2026, 10, 19, 14, 0, tzinfo=UTC),
        end=datetime(2026, 10, 19, 14, 45, tzinfo=UTC),
    )
    after = CONTENT.task_after_edit(TASK, moved, synced)
    assert after is not None

    assert not CONTENT.needs_patch(CONTENT.live_event(after), moved)
    assert CONTENT.task_after_edit(after, moved, CONTENT.live_event(after)) is None


def test_moving_the_event_moves_the_task() -> None:
    event = CONTENT.live_event(TASK)
    moved = replace(
        event,
        start=datetime(2026, 10, 19, 14, 0, tzinfo=UTC),
        end=datetime(2026, 10, 19, 14, 45, tzinfo=UTC),
    )

    assert CONTENT.task_after_edit(TASK, moved, event) == replace(
        TASK, due_datetime=datetime(2026, 10, 19, 14, 0, tzinfo=UTC), duration_minutes=45
    )


def test_retitling_the_event_retitles_the_task() -> None:
    event = CONTENT.live_event(TASK)

    after = CONTENT.task_after_edit(TASK, replace(event, summary="Write the report"), event)

    assert after == replace(TASK, content="Write the report")


def test_an_event_of_exactly_the_default_duration_keeps_the_task_without_a_length() -> None:
    event = CONTENT.live_event(TASK)
    moved = replace(
        event,
        start=datetime(2026, 10, 19, 14, 0, tzinfo=UTC),
        end=datetime(2026, 10, 19, 15, 0, tzinfo=UTC),
    )

    after = CONTENT.task_after_edit(TASK, moved, event)

    assert after is not None
    assert after.duration_minutes is None


def test_the_completed_and_reopened_events_differ_only_in_the_prefix_and_the_color() -> None:
    done = replace(TASK, checked=True, completed_at=datetime(2026, 10, 18, 10, 0, tzinfo=UTC))
    completed = CONTENT.live_event(done)
    reopened = CONTENT.live_event(replace(done, checked=False, completed_at=None))

    assert completed.summary == "✓ Write report"
    assert CONTENT.shows_completed(completed)
    assert not CONTENT.shows_completed(reopened)
    assert replace(completed, summary=reopened.summary, color_id=reopened.color_id) == reopened
