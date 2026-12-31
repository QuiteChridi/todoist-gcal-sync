import logging
import sqlite3
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from fakes import CalendarUnavailable, FakeCalendar, FakeTodoist
from todoist_gcal_sync.config import Config, load_config
from todoist_gcal_sync.domain import Event, Task
from todoist_gcal_sync.engine import run_cycle
from todoist_gcal_sync.event_content import EventContent, Names
from todoist_gcal_sync.reads import MassDeletion, StateMismatch
from todoist_gcal_sync.scope import NewTaskProjectError
from todoist_gcal_sync.state import StateStore

NOW = datetime(2026, 10, 17, 8, 0, tzinfo=UTC)


class World:
    """Both services, the state store and the config, wired into one cycle."""

    def __init__(self, config: Config) -> None:
        self.config = config
        self.todoist = FakeTodoist(now=NOW)
        self.calendar = FakeCalendar(now=NOW)
        self.store = StateStore.open(":memory:")
        self.now = NOW
        """The cycle's clock; tests move it to age history."""

    def cycle(self) -> None:
        run_cycle(self.todoist, self.calendar, self.store, self.config, clock=lambda: self.now)


def write_config(tmp_path: Path, body: str) -> Config:
    path = tmp_path / "config.yaml"
    path.write_text(body)
    return load_config(path)


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(write_config(tmp_path, ""))


def test_timed_task_becomes_timed_event_carrying_task_id(world: World) -> None:
    world.todoist.add_task(
        "t1",
        "Write report",
        due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=UTC),
        duration_minutes=30,
    )

    world.cycle()

    [event] = world.calendar.events()
    assert event.summary == "Write report"
    assert event.start == datetime(2026, 10, 18, 9, 0, tzinfo=UTC)
    assert event.end == datetime(2026, 10, 18, 9, 30, tzinfo=UTC)
    assert event.todoist_id == "t1"


def test_echo_suppression_second_cycle_without_user_changes_writes_nothing(world: World) -> None:
    world.todoist.add_task(
        "t1", "Write report", due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=UTC)
    )
    world.cycle()
    tasks_after_first_cycle = world.todoist.tasks()
    events_after_first_cycle = world.calendar.events()
    world.calendar.writes.clear()

    world.cycle()

    assert world.todoist.tasks() == tasks_after_first_cycle
    assert world.calendar.writes == []
    assert world.calendar.events() == events_after_first_cycle


def test_dry_run_logs_planned_writes_and_changes_nothing(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    world = World(write_config(tmp_path, "dry_run: true\n"))
    world.todoist.add_task(
        "t1", "Write report", due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=UTC)
    )
    tasks_before = world.todoist.tasks()

    with caplog.at_level(logging.INFO):
        world.cycle()

    assert "insert event" in caplog.text
    assert "Write report" in caplog.text
    assert world.calendar.events() == []
    assert world.calendar.writes == []
    assert world.todoist.tasks() == tasks_before


def test_switching_from_dry_run_to_live_carries_out_the_same_plan(tmp_path: Path) -> None:
    world = World(write_config(tmp_path, "dry_run: true\n"))
    world.todoist.add_task(
        "t1", "Write report", due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=UTC)
    )
    world.cycle()
    world.cycle()

    world.config = replace(world.config, dry_run=False)
    world.cycle()

    [event] = world.calendar.events()
    assert event.todoist_id == "t1"


def test_cycle_that_fails_partway_is_retried_without_duplicate_events(world: World) -> None:
    world.todoist.add_task(
        "t1", "Write report", due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=UTC)
    )
    world.todoist.add_task(
        "t2", "Call Anna", due_datetime=datetime(2026, 10, 18, 11, 0, tzinfo=UTC)
    )
    world.calendar.failing_tasks = {"t2"}
    with pytest.raises(CalendarUnavailable):
        world.cycle()

    world.calendar.failing_tasks = set()
    world.cycle()

    assert sorted(e.todoist_id or "" for e in world.calendar.events()) == ["t1", "t2"]


def test_expired_calendar_sync_token_falls_back_to_a_full_listing(world: World) -> None:
    world.todoist.add_task(
        "t1", "Write report", due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=UTC)
    )
    world.cycle()
    world.calendar.expire_sync_tokens()
    world.todoist.add_task(
        "t2", "Call Anna", due_datetime=datetime(2026, 10, 18, 11, 0, tzinfo=UTC)
    )

    world.cycle()
    world.calendar.writes.clear()
    world.cycle()

    assert sorted(e.todoist_id or "" for e in world.calendar.events()) == ["t1", "t2"]
    assert world.calendar.writes == []


def test_date_only_task_becomes_all_day_event(world: World) -> None:
    world.todoist.add_task("t1", "Pay rent", due_date=date(2026, 10, 18))

    world.cycle()

    [event] = world.calendar.events()
    assert event.summary == "Pay rent"
    assert event.start == date(2026, 10, 18)
    assert event.end == date(2026, 10, 19)
    assert event.todoist_id == "t1"


def test_title_change_updates_the_event(world: World) -> None:
    world.todoist.add_task(
        "t1", "Write report", due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=UTC)
    )
    world.cycle()
    [before] = world.calendar.events()

    world.todoist.update_task("t1", content="Write final report")
    world.cycle()

    [event] = world.calendar.events()
    assert event.id == before.id
    assert event.summary == "Write final report"
    assert event.start == datetime(2026, 10, 18, 9, 0, tzinfo=UTC)


def test_moving_the_task_moves_the_event_and_keeps_its_length(world: World) -> None:
    world.todoist.add_task(
        "t1",
        "Write report",
        due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=UTC),
        duration_minutes=30,
    )
    world.cycle()

    world.todoist.update_task("t1", due_datetime=datetime(2026, 10, 20, 14, 0, tzinfo=UTC))
    world.cycle()

    [event] = world.calendar.events()
    assert event.start == datetime(2026, 10, 20, 14, 0, tzinfo=UTC)
    assert event.end == datetime(2026, 10, 20, 14, 30, tzinfo=UTC)


def test_duration_change_resizes_the_event(world: World) -> None:
    world.todoist.add_task(
        "t1", "Write report", due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=UTC)
    )
    world.cycle()

    world.todoist.update_task("t1", duration_minutes=90)
    world.cycle()

    [event] = world.calendar.events()
    assert event.start == datetime(2026, 10, 18, 9, 0, tzinfo=UTC)
    assert event.end == datetime(2026, 10, 18, 10, 30, tzinfo=UTC)


def test_removing_the_duration_falls_back_to_the_configured_default(tmp_path: Path) -> None:
    world = World(write_config(tmp_path, "default_duration_minutes: 45\n"))
    world.todoist.add_task(
        "t1",
        "Write report",
        due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=UTC),
        duration_minutes=120,
    )
    world.cycle()

    world.todoist.update_task("t1", duration_minutes=None)
    world.cycle()

    [event] = world.calendar.events()
    assert event.end == datetime(2026, 10, 18, 9, 45, tzinfo=UTC)


def test_dropping_the_time_turns_the_event_all_day_and_back(world: World) -> None:
    world.todoist.add_task(
        "t1", "Write report", due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=UTC)
    )
    world.cycle()

    world.todoist.update_task("t1", due_datetime=None, due_date=date(2026, 10, 18))
    world.cycle()
    [all_day] = world.calendar.events()
    assert (all_day.start, all_day.end) == (date(2026, 10, 18), date(2026, 10, 19))

    world.todoist.update_task(
        "t1", due_datetime=datetime(2026, 10, 18, 15, 0, tzinfo=UTC), due_date=None
    )
    world.cycle()
    [timed] = world.calendar.events()
    assert (timed.start, timed.end) == (
        datetime(2026, 10, 18, 15, 0, tzinfo=UTC),
        datetime(2026, 10, 18, 16, 0, tzinfo=UTC),
    )
    assert timed.id == all_day.id


def test_moving_an_all_day_task_moves_the_event(world: World) -> None:
    world.todoist.add_task("t1", "Pay rent", due_date=date(2026, 10, 18))
    world.cycle()

    world.todoist.update_task("t1", due_date=date(2026, 11, 1))
    world.cycle()

    [event] = world.calendar.events()
    assert (event.start, event.end) == (date(2026, 11, 1), date(2026, 11, 2))


def test_removing_the_date_deletes_the_event(world: World) -> None:
    world.todoist.add_task(
        "t1", "Write report", due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=UTC)
    )
    world.todoist.add_task(
        "t2", "Call Anna", due_datetime=datetime(2026, 10, 18, 11, 0, tzinfo=UTC)
    )
    world.cycle()

    world.todoist.update_task("t1", due_datetime=None)
    world.cycle()

    assert [e.todoist_id for e in world.calendar.events()] == ["t2"]


def test_adding_a_date_to_an_undated_task_creates_an_event(world: World) -> None:
    world.todoist.add_task("t1", "Write report")
    world.cycle()
    assert world.calendar.events() == []

    world.todoist.update_task("t1", due_date=date(2026, 10, 18))
    world.cycle()

    [event] = world.calendar.events()
    assert event.todoist_id == "t1"


def test_date_removed_and_added_back_gives_a_fresh_event(world: World) -> None:
    world.todoist.add_task(
        "t1", "Write report", due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=UTC)
    )
    world.cycle()
    world.todoist.update_task("t1", due_datetime=None)
    world.cycle()

    world.todoist.update_task("t1", due_datetime=datetime(2026, 10, 19, 9, 0, tzinfo=UTC))
    world.cycle()

    [event] = world.calendar.events()
    assert event.todoist_id == "t1"
    assert event.start == datetime(2026, 10, 19, 9, 0, tzinfo=UTC)


def test_deleting_the_task_deletes_the_event(world: World) -> None:
    world.todoist.add_task(
        "t1", "Write report", due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=UTC)
    )
    world.todoist.add_task("t2", "Call Anna", due_date=date(2026, 10, 18))
    world.cycle()

    world.todoist.delete_task("t1")
    world.todoist.delete_task("t2")
    world.cycle()

    assert world.calendar.events() == []
    world.calendar.writes.clear()
    world.cycle()
    assert world.calendar.writes == []


VIENNA = ZoneInfo("Europe/Vienna")


def test_task_time_is_read_in_the_account_time_zone(world: World) -> None:
    world.todoist.add_task(
        "t1",
        "Write report",
        due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=VIENNA),
        duration_minutes=30,
    )

    world.cycle()

    [event] = world.calendar.events()
    assert event.start == datetime(2026, 10, 18, 7, 0, tzinfo=UTC)
    assert event.end == datetime(2026, 10, 18, 7, 30, tzinfo=UTC)


def test_duration_is_elapsed_time_across_a_daylight_saving_change(world: World) -> None:
    # Vienna leaves summer time at 03:00 on 2026-10-25; 01:30 is 23:30 UTC.
    world.todoist.add_task(
        "t1",
        "Night shift",
        due_datetime=datetime(2026, 10, 25, 1, 30, tzinfo=VIENNA),
        duration_minutes=90,
    )

    world.cycle()

    [event] = world.calendar.events()
    assert event.start == datetime(2026, 10, 24, 23, 30, tzinfo=UTC)
    assert event.end == datetime(2026, 10, 25, 1, 0, tzinfo=UTC)
    world.calendar.writes.clear()
    world.cycle()
    assert world.calendar.writes == []


NEW_YORK = ZoneInfo("America/New_York")


def test_a_changed_account_time_zone_moves_the_events_of_floating_times_only(
    world: World,
) -> None:
    world.todoist.timezone = "Europe/Vienna"
    world.todoist.add_task("open", "Write report", due_datetime=datetime(2026, 10, 18, 9, 0))
    world.todoist.add_task("done", "Call Anna", due_datetime=datetime(2026, 10, 16, 9, 0))
    world.todoist.add_task(
        "fixed", "Standup", due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=NEW_YORK)
    )
    world.todoist.add_task(
        "plants", "Water plants", due_datetime=datetime(2026, 10, 17, 9, 0), repeat_days=1
    )
    world.cycle()
    world.todoist.complete_task("done")
    world.todoist.complete_task("plants")
    world.cycle()
    world.calendar.writes.clear()

    world.todoist.timezone = "America/New_York"
    world.cycle()

    # 9:00 in New York is 13:00 UTC; it was 7:00 UTC in Vienna.
    assert {(e.todoist_id, e.history_copy): e.start for e in world.calendar.events()} == {
        ("open", False): datetime(2026, 10, 18, 13, 0, tzinfo=UTC),
        ("done", False): datetime(2026, 10, 16, 13, 0, tzinfo=UTC),
        ("fixed", False): datetime(2026, 10, 18, 13, 0, tzinfo=UTC),
        ("plants", False): datetime(2026, 10, 18, 13, 0, tzinfo=UTC),
        ("plants", True): datetime(2026, 10, 17, 7, 0, tzinfo=UTC),
    }
    patched = sorted(
        event.todoist_id or "" for kind, event in world.calendar.writes if isinstance(event, Event)
    )
    assert patched == ["done", "open", "plants"]
    assert {kind for kind, _ in world.calendar.writes} == {"patch"}
    _assert_quiet_afterwards(world)


def test_a_calendar_edit_after_a_zone_change_is_written_back_in_the_new_zone(
    world: World,
) -> None:
    world.todoist.timezone = "Europe/Vienna"
    world.todoist.add_task("t1", "Write report", due_datetime=datetime(2026, 10, 18, 9, 0))
    world.cycle()
    world.todoist.timezone = "America/New_York"
    world.cycle()

    _edit_event(
        world,
        start=datetime(2026, 10, 18, 14, 0, tzinfo=UTC),
        end=datetime(2026, 10, 18, 15, 0, tzinfo=UTC),
    )
    world.cycle()

    due = _only_task(world).due_datetime
    assert due is not None
    assert (due.tzinfo, due.hour) == (NEW_YORK, 10)
    _assert_quiet_afterwards(world)


def test_cycle_failing_partway_through_updates_and_deletes_is_completed_next_cycle(
    world: World,
) -> None:
    world.todoist.add_task(
        "t1", "Write report", due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=UTC)
    )
    world.todoist.add_task(
        "t2", "Call Anna", due_datetime=datetime(2026, 10, 18, 11, 0, tzinfo=UTC)
    )
    world.todoist.add_task("t3", "Pay rent", due_date=date(2026, 10, 18))
    world.cycle()
    world.todoist.update_task("t1", content="Write final report")
    world.todoist.delete_task("t3")
    world.todoist.update_task("t2", due_datetime=datetime(2026, 10, 19, 11, 0, tzinfo=UTC))
    world.todoist.add_task("t4", "Book flights", due_date=date(2026, 10, 20))
    world.calendar.failing_tasks = {"t2"}
    with pytest.raises(CalendarUnavailable):
        world.cycle()

    world.calendar.failing_tasks = set()
    world.calendar.writes.clear()
    world.cycle()

    events = {e.todoist_id or "": e for e in world.calendar.events()}
    assert sorted(events) == ["t1", "t2", "t4"]
    assert events["t1"].summary == "Write final report"
    assert events["t2"].start == datetime(2026, 10, 19, 11, 0, tzinfo=UTC)
    # The t1 patch went through before the failure and isn't repeated.
    assert sorted(kind for kind, _ in world.calendar.writes) == ["delete", "insert", "patch"]


def test_dry_run_logs_planned_patches_and_deletes_and_changes_nothing(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    world.todoist.add_task(
        "t1", "Write report", due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=UTC)
    )
    world.todoist.add_task(
        "t2", "Call Anna", due_datetime=datetime(2026, 10, 18, 11, 0, tzinfo=UTC)
    )
    world.cycle()
    events_before = world.calendar.events()
    world.calendar.writes.clear()
    world.todoist.update_task("t1", content="Write final report")
    world.todoist.delete_task("t2")
    world.config = replace(world.config, dry_run=True)

    with caplog.at_level(logging.INFO):
        world.cycle()

    assert "patch event" in caplog.text
    assert "Write final report" in caplog.text
    assert "delete event" in caplog.text
    assert world.calendar.writes == []
    assert world.calendar.events() == events_before

    world.config = replace(world.config, dry_run=False)
    world.cycle()
    [event] = world.calendar.events()
    assert event.summary == "Write final report"


def test_deleting_the_event_keeps_the_task_and_removes_its_date(world: World) -> None:
    world.todoist.add_task(
        "t1", "Write report", due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=UTC)
    )
    world.todoist.add_task("t2", "Call Anna", due_date=date(2026, 10, 18))
    world.cycle()
    [event] = [e for e in world.calendar.events() if e.todoist_id == "t1"]

    world.calendar.user_deletes_event(event.id or "")
    world.cycle()

    tasks = {t.id: t for t in world.todoist.tasks()}
    assert tasks["t1"].content == "Write report"
    assert (tasks["t1"].due_datetime, tasks["t1"].due_date) == (None, None)
    assert tasks["t2"].due_date == date(2026, 10, 18)
    assert [e.todoist_id for e in world.calendar.events()] == ["t2"]


def test_task_whose_event_was_deleted_gets_a_new_event_when_dated_again(world: World) -> None:
    world.todoist.add_task(
        "t1", "Write report", due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=UTC)
    )
    world.cycle()
    [event] = world.calendar.events()
    world.calendar.user_deletes_event(event.id or "")
    world.cycle()

    world.todoist.update_task("t1", due_datetime=datetime(2026, 10, 20, 9, 0, tzinfo=UTC))
    world.cycle()

    [new_event] = world.calendar.events()
    assert new_event.todoist_id == "t1"
    assert new_event.start == datetime(2026, 10, 20, 9, 0, tzinfo=UTC)


def test_deleting_the_event_of_a_task_already_gone_from_todoist_forgets_the_task(
    world: World,
) -> None:
    world.todoist.add_task(
        "t1", "Write report", due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=UTC)
    )
    world.cycle()
    [event] = world.calendar.events()
    world.todoist.delete_task("t1")
    # As left by an earlier version whose full read skipped past the tombstone.
    world.store.set_sync_tokens(
        todoist=world.todoist.fetch_changes(None).sync_token,
        calendar=world.store.sync_token("calendar") or "",
        rules_fingerprint=world.store.rules_fingerprint() or "",
        timezone=world.store.timezone() or "",
    )
    world.calendar.user_deletes_event(event.id or "")

    world.cycle()

    assert world.todoist.tasks() == []
    assert world.calendar.events() == []
    assert world.store.synced() == {}
    _assert_quiet_afterwards(world)


def _change_rules(world: World) -> None:
    world.config = replace(world.config, completed_prefix="Done: ")


def _change_timezone(world: World) -> None:
    world.todoist.timezone = "Europe/Vienna"


@pytest.mark.parametrize("full_read", [_change_rules, _change_timezone])
def test_task_deleted_before_a_full_read_loses_its_event(
    world: World, full_read: Callable[[World], None]
) -> None:
    world.todoist.add_task(
        "t1", "Write report", due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=UTC)
    )
    world.todoist.add_task("t2", "Call Anna", due_date=date(2026, 10, 18))
    world.cycle()
    world.todoist.delete_task("t1")
    full_read(world)

    world.cycle()

    assert [e.todoist_id for e in world.calendar.events()] == ["t2"]
    assert list(world.store.synced()) == ["t2"]
    _assert_quiet_afterwards(world)


def test_deleting_a_project_deletes_the_events_of_its_tasks(world: World) -> None:
    world.todoist.add_project("p1", "Errands")
    world.todoist.add_task("t1", "Buy milk", due_date=date(2026, 10, 18), project_id="p1")
    world.todoist.add_task("t2", "Call Anna", due_date=date(2026, 10, 18))
    world.cycle()

    world.todoist.delete_project("p1")
    world.cycle()

    assert [e.todoist_id for e in world.calendar.events()] == ["t2"]
    assert list(world.store.synced()) == ["t2"]
    _assert_quiet_afterwards(world)


def test_archiving_a_project_keeps_the_events_of_its_tasks(world: World) -> None:
    world.todoist.add_project("p1", "Errands")
    world.todoist.add_task("t1", "Buy milk", due_date=date(2026, 10, 18), project_id="p1")
    world.cycle()
    events = world.calendar.events()

    world.todoist.archive_project("p1")
    world.cycle()
    _change_timezone(world)
    world.cycle()

    assert world.calendar.events() == events
    assert list(world.store.synced()) == ["t1"]
    assert world.todoist.missing_task_checks == [["t1"], ["t1"]]


def test_a_full_read_checks_no_task_completed_before_the_history_window(world: World) -> None:
    world.todoist.add_task("t1", "Old chore", due_date=date(2026, 10, 18))
    world.todoist.add_task("t2", "Recent chore", due_date=date(2026, 10, 18))
    world.cycle()
    world.todoist.complete_task("t1")
    world.cycle()
    world.now = world.todoist.now = NOW + timedelta(days=40)
    world.todoist.delete_task("t2")

    _change_timezone(world)
    world.cycle()

    assert world.todoist.missing_task_checks == [["t2"]]


LATER = datetime(2026, 10, 17, 8, 5, tzinfo=UTC)
LATER_STILL = datetime(2026, 10, 17, 8, 10, tzinfo=UTC)


def test_task_edited_after_its_event_was_deleted_keeps_its_date_and_gets_a_new_event(
    world: World,
) -> None:
    world.todoist.add_task(
        "t1", "Write report", due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=UTC)
    )
    world.cycle()
    [event] = world.calendar.events()
    world.calendar.now = LATER
    world.calendar.user_deletes_event(event.id or "")
    world.todoist.now = LATER_STILL
    world.todoist.update_task("t1", content="Write final report")

    world.cycle()

    [task] = world.todoist.tasks()
    assert task.due_datetime == datetime(2026, 10, 18, 9, 0, tzinfo=UTC)
    [new_event] = world.calendar.events()
    assert new_event.todoist_id == "t1"
    assert new_event.summary == "Write final report"


def test_event_deleted_after_the_task_was_edited_removes_the_date(world: World) -> None:
    world.todoist.add_task(
        "t1", "Write report", due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=UTC)
    )
    world.cycle()
    [event] = world.calendar.events()
    world.todoist.now = LATER
    world.todoist.update_task("t1", content="Write final report")
    world.calendar.now = LATER_STILL
    world.calendar.user_deletes_event(event.id or "")

    world.cycle()

    [task] = world.todoist.tasks()
    assert task.content == "Write final report"
    assert task.due_datetime is None
    assert world.calendar.events() == []


def test_task_and_its_event_both_deleted_needs_no_writes(world: World) -> None:
    world.todoist.add_task(
        "t1", "Write report", due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=UTC)
    )
    world.cycle()
    [event] = world.calendar.events()
    world.calendar.user_deletes_event(event.id or "")
    world.todoist.now = LATER
    world.todoist.delete_task("t1")
    world.calendar.writes.clear()

    world.cycle()

    assert world.todoist.tasks() == []
    assert world.calendar.events() == []
    assert world.calendar.writes == []


def test_cycles_after_a_calendar_deletion_write_nothing(world: World) -> None:
    world.todoist.add_task(
        "t1", "Write report", due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=UTC)
    )
    world.cycle()
    [event] = world.calendar.events()
    world.calendar.user_deletes_event(event.id or "")
    world.cycle()
    tasks_after = world.todoist.tasks()
    world.calendar.writes.clear()

    world.todoist.now = LATER
    world.calendar.now = LATER
    world.cycle()
    world.cycle()

    assert world.todoist.tasks() == tasks_after
    assert world.calendar.writes == []


def test_our_own_event_deletes_are_not_sent_back_to_todoist(world: World) -> None:
    world.todoist.add_task(
        "t1", "Write report", due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=UTC)
    )
    world.todoist.add_task(
        "t2", "Call Anna", due_datetime=datetime(2026, 10, 18, 11, 0, tzinfo=UTC)
    )
    world.cycle()
    world.todoist.update_task("t1", due_datetime=None)
    world.cycle()
    world.todoist.update_task("t1", due_datetime=datetime(2026, 10, 19, 9, 0, tzinfo=UTC))
    world.todoist.now = LATER

    world.cycle()

    tasks = {t.id: t for t in world.todoist.tasks()}
    assert tasks["t1"].due_datetime == datetime(2026, 10, 19, 9, 0, tzinfo=UTC)
    assert sorted(e.todoist_id or "" for e in world.calendar.events()) == ["t1", "t2"]


def test_dry_run_logs_the_planned_date_removal_and_changes_nothing(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    world.todoist.add_task(
        "t1", "Write report", due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=UTC)
    )
    world.cycle()
    [event] = world.calendar.events()
    world.calendar.user_deletes_event(event.id or "")
    tasks_before = world.todoist.tasks()
    world.calendar.writes.clear()
    world.config = replace(world.config, dry_run=True)

    with caplog.at_level(logging.INFO):
        world.cycle()

    assert "remove the due date of task t1" in caplog.text
    assert world.todoist.tasks() == tasks_before
    assert world.calendar.writes == []

    world.config = replace(world.config, dry_run=False)
    world.cycle()
    [task] = world.todoist.tasks()
    assert task.due_datetime is None


def test_dry_run_plans_every_write_kind_and_going_live_carries_out_the_plan(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    # Later tickets add their write kind to this world instead of writing
    # their own dry-run test.
    world.todoist.add_task(
        "patched", "Write report", due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=UTC)
    )
    world.todoist.add_task(
        "deleted", "Call Anna", due_datetime=datetime(2026, 10, 18, 11, 0, tzinfo=UTC)
    )
    world.todoist.add_task("undated", "Pay rent", due_date=date(2026, 10, 18))
    world.todoist.add_task("kept", "Book flights", due_date=date(2026, 10, 19))
    world.cycle()
    events = {e.todoist_id or "": e for e in world.calendar.events()}
    world.todoist.update_task("patched", content="Write final report")
    world.todoist.delete_task("deleted")
    world.calendar.now = LATER
    world.calendar.user_deletes_event(events["undated"].id or "")
    world.calendar.user_deletes_event(events["kept"].id or "")
    world.todoist.now = LATER_STILL
    world.todoist.update_task("kept", content="Book cheap flights")
    world.todoist.add_task("inserted", "Water plants", due_date=date(2026, 10, 20))
    tasks_before = world.todoist.tasks()
    events_before = world.calendar.events()
    world.calendar.writes.clear()
    world.config = replace(world.config, dry_run=True)

    for _ in range(2):  # The second dry run plans the same writes again.
        caplog.clear()
        with caplog.at_level(logging.INFO):
            world.cycle()

        for planned in [
            f"would patch event {events['patched'].id} to 'Write final report'",
            f"would delete event {events['deleted'].id}",
            f"would remove the due date of task undated, whose event {events['undated'].id} was deleted",
            "would keep the date of task kept",
            "would insert event 'Book cheap flights'",
            "would insert event 'Water plants'",
        ]:
            assert planned in caplog.text
        assert world.todoist.tasks() == tasks_before
        assert world.calendar.events() == events_before
        assert world.calendar.writes == []

    world.config = replace(world.config, dry_run=False)
    world.cycle()

    tasks = {t.id: t for t in world.todoist.tasks()}
    assert tasks["undated"].due_date is None
    assert tasks["kept"].due_date == date(2026, 10, 19)
    patched_id = events["patched"].id
    events = {e.todoist_id or "": e for e in world.calendar.events()}
    assert sorted(events) == ["inserted", "kept", "patched"]
    assert events["patched"].id == patched_id
    assert events["patched"].summary == "Write final report"
    assert events["kept"].summary == "Book cheap flights"
    assert events["inserted"].summary == "Water plants"


def test_event_description_carries_the_task_context_and_a_link(world: World) -> None:
    world.todoist.add_project("work", "Work")
    world.todoist.add_task(
        "t1",
        "Write report",
        due_date=date(2026, 10, 18),
        description="Use the Q3 numbers.",
        project_id="work",
        labels=("urgent", "email"),
    )

    world.cycle()

    [event] = world.calendar.events()
    assert event.description == (
        "Use the Q3 numbers.\n"
        "\n"
        "Project: Work\n"
        "Labels: @urgent, @email\n"
        "https://app.todoist.com/app/task/t1"
    )


def test_events_have_no_reminders(world: World) -> None:
    world.todoist.add_task(
        "t1", "Write report", due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=UTC)
    )

    world.cycle()

    [event] = world.calendar.events()
    assert not event.default_reminders


def test_subtask_event_has_the_plain_title_and_names_the_parent(world: World) -> None:
    world.todoist.add_task("t0", "Write report")
    world.cycle()
    world.todoist.add_task("t1", "Draft the intro", due_date=date(2026, 10, 18), parent_id="t0")

    world.cycle()

    [event] = world.calendar.events()
    assert event.summary == "Draft the intro"
    assert event.description == (
        "Project: Inbox\nParent: Write report\nhttps://app.todoist.com/app/task/t1"
    )


def test_changing_the_project_labels_or_parent_updates_the_description(world: World) -> None:
    world.todoist.add_project("work", "Work")
    world.todoist.add_task("t0", "Write report")
    world.todoist.add_task("t1", "Draft the intro", due_date=date(2026, 10, 18))
    world.cycle()
    [before] = world.calendar.events()

    world.todoist.update_task("t1", project_id="work", labels=("deep",), parent_id="t0")
    world.cycle()

    [event] = world.calendar.events()
    assert event.id == before.id
    assert event.description == (
        "Project: Work\nLabels: @deep\nParent: Write report\nhttps://app.todoist.com/app/task/t1"
    )


def test_calendar_side_description_edit_is_overwritten_and_never_reaches_the_task(
    world: World,
) -> None:
    world.todoist.add_task(
        "t1", "Write report", due_date=date(2026, 10, 18), description="Use the Q3 numbers."
    )
    world.cycle()
    [synced] = world.calendar.events()

    world.calendar.user_edits_event(
        synced.id or "", description="My own notes", default_reminders=True
    )
    world.cycle()

    [task] = world.todoist.tasks()
    assert task.description == "Use the Q3 numbers."
    [event] = world.calendar.events()
    assert event.description == synced.description
    assert not event.default_reminders
    world.calendar.writes.clear()
    world.cycle()
    assert world.calendar.writes == []


def test_description_edit_is_overwritten_when_the_task_changed_without_touching_its_event(
    world: World,
) -> None:
    world.todoist.add_task("t1", "Write report", due_date=date(2026, 10, 18))
    world.cycle()
    [synced] = world.calendar.events()

    world.calendar.user_edits_event(synced.id or "", description="My own notes")
    world.todoist.update_task("t1")  # e.g. a priority change, which events don't show
    world.cycle()

    [event] = world.calendar.events()
    assert event.description == synced.description


# -- scope: excluded projects and the exclude label --

TOMORROW_9 = datetime(2026, 10, 18, 9, 0, tzinfo=UTC)


def test_tasks_in_excluded_projects_and_their_sub_projects_get_no_events(tmp_path: Path) -> None:
    world = World(write_config(tmp_path, "exclude_projects: [Private]\n"))
    world.todoist.add_project("p", "Private")
    world.todoist.add_project("p1", "Diary", parent_id="p")
    world.todoist.add_project("p2", "Year", parent_id="p1")
    world.todoist.add_project("w", "Work")
    for id, project in [("a", "p"), ("b", "p1"), ("c", "p2"), ("d", "w")]:
        world.todoist.add_task(id, id, due_datetime=TOMORROW_9, project_id=project)

    world.cycle()

    assert [e.todoist_id for e in world.calendar.events()] == ["d"]


def test_unknown_excluded_project_name_is_logged_and_the_sync_continues(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    world = World(write_config(tmp_path, "exclude_projects: [Nope]\n"))
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)

    with caplog.at_level(logging.WARNING):
        world.cycle()

    assert "Nope" in caplog.text
    assert [e.todoist_id for e in world.calendar.events()] == ["t1"]


def test_task_with_the_exclude_label_gets_no_event(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9, labels=("nocal",))

    world.cycle()

    assert world.calendar.events() == []


def test_adding_and_removing_the_exclude_label_deletes_and_recreates_the_event(
    world: World,
) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.cycle()

    world.todoist.update_task("t1", labels=("nocal",))
    world.cycle()
    assert world.calendar.events() == []

    world.todoist.update_task("t1", labels=())
    world.cycle()
    assert [e.todoist_id for e in world.calendar.events()] == ["t1"]


def test_moving_a_task_into_and_out_of_an_excluded_project(tmp_path: Path) -> None:
    world = World(write_config(tmp_path, "exclude_projects: [Private]\n"))
    world.todoist.add_project("p", "Private")
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.cycle()

    world.todoist.update_task("t1", project_id="p")
    world.cycle()
    assert world.calendar.events() == []

    world.todoist.update_task("t1", project_id="inbox")
    world.cycle()
    assert [e.todoist_id for e in world.calendar.events()] == ["t1"]


def test_changing_the_exclude_list_reaches_tasks_that_did_not_change(tmp_path: Path) -> None:
    world = World(write_config(tmp_path, ""))
    world.todoist.add_project("p", "Private")
    world.todoist.add_project("w", "Work")
    world.todoist.add_task("a", "a", due_datetime=TOMORROW_9, project_id="p")
    world.todoist.add_task("b", "b", due_datetime=TOMORROW_9, project_id="w")
    world.cycle()
    world.calendar.writes.clear()

    world.config = replace(world.config, exclude_projects=("Private",))
    world.cycle()
    assert [e.todoist_id for e in world.calendar.events()] == ["b"]
    assert world.calendar.writes == [("delete", "evt1")]

    world.calendar.writes.clear()
    world.config = replace(world.config, exclude_projects=())
    world.cycle()
    assert sorted(e.todoist_id or "" for e in world.calendar.events()) == ["a", "b"]
    assert [kind for kind, _ in world.calendar.writes] == ["insert"]


def test_changing_the_exclude_label_reaches_tasks_that_did_not_change(world: World) -> None:
    world.todoist.add_task("a", "a", due_datetime=TOMORROW_9, labels=("private",))
    world.cycle()

    world.config = replace(world.config, exclude_label="private")
    world.cycle()

    assert world.calendar.events() == []


def test_an_unchanged_scope_does_not_read_all_of_todoist_again(world: World) -> None:
    world.todoist.add_task("a", "a", due_datetime=TOMORROW_9)
    world.cycle()
    tokens: list[str | None] = []
    original = world.todoist.fetch_changes
    world.todoist.fetch_changes = lambda token: (tokens.append(token), original(token))[1]  # type: ignore[method-assign]

    world.cycle()

    assert tokens[0] is not None


def _count_name_reads(world: World) -> list[str]:
    """Records each read of project names and task titles from Todoist."""
    reads: list[str] = []
    projects, task_titles = world.todoist.projects, world.todoist.task_titles
    world.todoist.projects = lambda: (reads.append("projects"), projects())[1]  # type: ignore[method-assign]
    world.todoist.task_titles = lambda ids: (
        reads.append(f"titles {','.join(ids)}"),
        task_titles(ids),
    )[1]  # type: ignore[method-assign]
    return reads


@pytest.mark.parametrize(
    ("config", "expected"),
    [
        # The project list, to check the new-task project.
        ("", ["projects"]),
        ("create_tasks_from_events: false\n", []),
    ],
)
def test_a_cycle_without_changes_reads_no_task_titles(
    tmp_path: Path, config: str, expected: list[str]
) -> None:
    world = World(write_config(tmp_path, config))
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.cycle()
    world.cycle()
    reads = _count_name_reads(world)

    world.cycle()

    assert reads == expected


def test_an_edited_event_reads_the_names_of_its_task_once(world: World) -> None:
    world.todoist.add_task("p", "Write report")
    world.todoist.add_task("t1", "Outline", due_datetime=TOMORROW_9, parent_id="p")
    world.todoist.add_task("t2", "Draft", due_datetime=TOMORROW_9, parent_id="p")
    world.cycle()
    world.cycle()
    reads = _count_name_reads(world)

    for event in world.calendar.events():
        world.calendar.user_edits_event(event.id or "", summary=f"{event.summary}!")
    world.cycle()

    assert reads == ["projects", "titles p"]


def test_exclude_label_matches_regardless_of_case(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9, labels=("NoCal",))

    world.cycle()

    assert world.calendar.events() == []


# -- completion color and the history window --


def test_completing_a_task_makes_its_event_green_with_a_check_prefix(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.cycle()
    [open_event] = world.calendar.events()
    assert open_event.color_id is None
    assert open_event.summary == "Write report"

    world.todoist.complete_task("t1")
    world.cycle()

    [done_event] = world.calendar.events()
    assert done_event.id == open_event.id
    assert done_event.color_id == "10"
    assert done_event.summary == "✓ Write report"


def test_reopening_a_task_takes_the_color_and_prefix_away(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.cycle()
    world.todoist.complete_task("t1")
    world.cycle()

    world.todoist.reopen_task("t1")
    world.cycle()

    [event] = world.calendar.events()
    assert event.color_id is None
    assert event.summary == "Write report"


def test_a_completed_task_is_stable_across_cycles(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.todoist.complete_task("t1")
    world.cycle()
    world.calendar.writes.clear()

    world.cycle()

    assert world.calendar.writes == []


def test_completing_a_task_that_was_overdue_for_longer_than_the_window_still_turns_it_green(
    world: World,
) -> None:
    world.todoist.add_task("t1", "Old chore", due_date=date(2026, 8, 1))
    world.cycle()

    world.todoist.complete_task("t1")
    world.cycle()

    [event] = world.calendar.events()
    assert event.color_id == "10"


def test_a_task_completed_longer_ago_than_the_window_is_left_alone(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.cycle()
    world.calendar.writes.clear()

    world.todoist.now = NOW - timedelta(days=40)
    world.todoist.complete_task("t1")
    world.cycle()

    assert world.calendar.writes == []
    [event] = world.calendar.events()
    assert event.summary == "Write report"


def test_events_that_aged_out_of_the_window_are_not_reprocessed_or_deleted(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.todoist.complete_task("t1")
    world.cycle()
    [event] = world.calendar.events()
    world.now = NOW + timedelta(days=40)
    world.calendar.writes.clear()

    world.calendar.user_edits_event(event.id or "", description="my notes")
    world.cycle()
    assert [e.description for e in world.calendar.events()] == ["my notes"]

    world.calendar.user_deletes_event(event.id or "")
    world.cycle()
    assert world.calendar.writes == []
    assert world.todoist.tasks()[0].due_datetime == TOMORROW_9


def test_a_full_read_also_syncs_tasks_completed_within_the_window(world: World) -> None:
    world.todoist.now = NOW - timedelta(days=5)
    world.todoist.add_task("recent", "Recent", due_datetime=TOMORROW_9)
    world.todoist.complete_task("recent")
    world.todoist.now = NOW - timedelta(days=40)
    world.todoist.add_task("old", "Old", due_datetime=TOMORROW_9)
    world.todoist.complete_task("old")

    world.cycle()

    [event] = world.calendar.events()
    assert (event.todoist_id, event.color_id, event.summary) == ("recent", "10", "✓ Recent")


def test_the_history_window_is_configurable_and_changing_it_reaches_older_completions(
    tmp_path: Path,
) -> None:
    world = World(write_config(tmp_path, "history_window_days: 7\n"))
    world.todoist.now = NOW - timedelta(days=20)
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.todoist.complete_task("t1")
    world.cycle()
    assert world.calendar.events() == []

    world.config = replace(world.config, history_window_days=30)
    world.cycle()

    assert [e.todoist_id for e in world.calendar.events()] == ["t1"]


def test_a_task_reopened_between_the_two_reads_of_a_full_read_stays_open(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.todoist.complete_task("t1")
    open_read = world.todoist.fetch_changes
    completed_read = world.todoist.completed_tasks
    stale = completed_read(NOW - timedelta(days=30), NOW)
    world.todoist.now = NOW + timedelta(minutes=1)
    world.todoist.reopen_task("t1")
    world.todoist.completed_tasks = lambda since, until: stale  # type: ignore[method-assign]
    assert open_read(None).tasks[0].checked is False

    world.cycle()

    [event] = world.calendar.events()
    assert event.summary == "Write report"


def _by_day(world: World) -> list[tuple[object, str, str | None]]:
    return sorted(
        ((e.start, e.summary, e.color_id) for e in world.calendar.events()),
        key=lambda row: str(row[0]),
    )


def test_a_recurring_task_shows_only_its_next_occurrence(world: World) -> None:
    world.todoist.add_task("t1", "Water plants", due_datetime=TOMORROW_9, repeat_days=1)

    world.cycle()

    [event] = world.calendar.events()
    assert event.start == TOMORROW_9


def test_completing_an_occurrence_leaves_a_green_history_copy_and_moves_the_live_event(
    world: World,
) -> None:
    world.todoist.add_task("t1", "Water plants", due_datetime=TOMORROW_9, repeat_days=1)
    world.cycle()

    world.todoist.complete_task("t1")
    world.cycle()

    assert _by_day(world) == [
        (TOMORROW_9, "✓ Water plants", "10"),
        (TOMORROW_9 + timedelta(days=1), "Water plants", None),
    ]


def test_date_only_recurring_tasks_leave_history_copies_too(world: World) -> None:
    world.todoist.add_task("t1", "Water plants", due_date=date(2026, 10, 18), repeat_days=1)
    world.cycle()

    world.todoist.complete_task("t1")
    world.cycle()

    assert _by_day(world) == [
        (date(2026, 10, 18), "✓ Water plants", "10"),
        (date(2026, 10, 19), "Water plants", None),
    ]


def test_a_completion_is_detected_without_the_activity_log(world: World) -> None:
    world.todoist.add_task("t1", "Water plants", due_datetime=TOMORROW_9, repeat_days=1)
    world.cycle()
    world.todoist.activity_log_lags = True

    world.todoist.complete_task("t1")
    world.cycle()

    assert _by_day(world) == [
        (TOMORROW_9, "✓ Water plants", "10"),
        (TOMORROW_9 + timedelta(days=1), "Water plants", None),
    ]


def test_both_signals_of_one_completion_leave_a_single_history_copy(world: World) -> None:
    world.todoist.add_task("t1", "Water plants", due_datetime=TOMORROW_9, repeat_days=1)
    world.cycle()
    world.todoist.complete_task("t1")
    world.cycle()
    world.calendar.writes.clear()

    world.cycle()
    world.cycle()

    assert len(world.calendar.events()) == 2
    assert world.calendar.writes == []


def test_a_failed_cycle_retried_leaves_a_single_history_copy(world: World) -> None:
    world.todoist.add_task("t1", "Water plants", due_datetime=TOMORROW_9, repeat_days=1)
    world.cycle()
    world.todoist.complete_task("t1")
    world.calendar.failing_patch_tasks.add("t1")
    with pytest.raises(CalendarUnavailable):
        world.cycle()
    world.calendar.failing_patch_tasks.clear()

    world.cycle()

    assert _by_day(world) == [
        (TOMORROW_9, "✓ Water plants", "10"),
        (TOMORROW_9 + timedelta(days=1), "Water plants", None),
    ]


def test_two_occurrences_completed_between_cycles_leave_two_history_copies(world: World) -> None:
    world.todoist.add_task("t1", "Water plants", due_datetime=TOMORROW_9, repeat_days=1)
    world.cycle()

    world.todoist.complete_task("t1")
    world.todoist.complete_task("t1")
    world.cycle()

    assert _by_day(world) == [
        (TOMORROW_9, "✓ Water plants", "10"),
        (TOMORROW_9 + timedelta(days=1), "✓ Water plants", "10"),
        (TOMORROW_9 + timedelta(days=2), "Water plants", None),
    ]


def test_rescheduling_a_recurring_task_leaves_no_history_copy(world: World) -> None:
    world.todoist.add_task("t1", "Water plants", due_datetime=TOMORROW_9, repeat_days=1)
    world.cycle()

    world.todoist.update_task("t1", due_datetime=TOMORROW_9 + timedelta(days=3))
    world.cycle()

    assert _by_day(world) == [(TOMORROW_9 + timedelta(days=3), "Water plants", None)]


def test_history_copies_are_marked_apart_from_the_live_event(world: World) -> None:
    world.todoist.add_task("t1", "Water plants", due_datetime=TOMORROW_9, repeat_days=1)
    world.cycle()
    world.todoist.complete_task("t1")
    world.cycle()

    marked = {e.start: e.history_copy for e in world.calendar.events()}

    assert marked == {TOMORROW_9: True, TOMORROW_9 + timedelta(days=1): False}


def test_edits_to_a_history_copy_are_ignored_and_restored(world: World) -> None:
    world.todoist.add_task("t1", "Water plants", due_datetime=TOMORROW_9, repeat_days=1)
    world.cycle()
    world.todoist.complete_task("t1")
    world.cycle()
    copy = next(e for e in world.calendar.events() if e.history_copy)
    tasks_before = world.todoist.tasks()

    world.calendar.user_edits_event(
        copy.id or "",
        color_id=None,
        summary="Something else",
        start=TOMORROW_9 + timedelta(hours=1),
    )
    world.cycle()

    assert world.todoist.tasks() == tasks_before
    restored = next(e for e in world.calendar.events() if e.id == copy.id)
    assert (restored.summary, restored.start, restored.color_id) == (copy.summary, copy.start, "10")
    _assert_quiet_afterwards(world)


def test_a_completion_older_than_the_history_window_leaves_no_history_copy(world: World) -> None:
    world.todoist.add_task("t1", "Water plants", due_datetime=TOMORROW_9, repeat_days=1)
    world.cycle()
    world.todoist.complete_task("t1")

    world.now += timedelta(days=40)
    world.cycle()

    assert _by_day(world) == [(TOMORROW_9 + timedelta(days=1), "Water plants", None)]


def test_a_recurring_task_completed_for_good_turns_green_like_any_task(world: World) -> None:
    world.todoist.add_task("t1", "Water plants", due_datetime=TOMORROW_9, repeat_days=1)
    world.cycle()

    world.todoist.complete_task("t1")
    world.todoist.update_task("t1", checked=True, completed_at=world.todoist.now)
    world.cycle()

    live = [e for e in world.calendar.events() if not e.history_copy]
    assert [(e.summary, e.color_id) for e in live] == [("✓ Water plants", "10")]


def _completed_live_event_and_history_copy(world: World, settle: bool = True) -> None:
    """A completed task, and a recurring task with a history copy that was
    renamed since, synced; `settle` adds a cycle that sees the echoes."""
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.todoist.add_task("t2", "Water plants", due_date=date(2026, 10, 18), repeat_days=1)
    world.cycle()
    world.todoist.complete_task("t1")
    world.todoist.complete_task("t2")
    world.cycle()
    world.todoist.update_task("t2", content="Water the plants")
    world.cycle()
    if settle:
        world.cycle()


def _disturb(world: World, disturbance: str) -> None:
    """Something else that happens in the cycle after a change of the completed color or prefix."""
    [done] = [e for e in world.calendar.events() if e.todoist_id == "t1"]
    if disturbance == "410":
        world.calendar.expire_sync_tokens()
    elif disturbance == "event edit":
        world.calendar.user_edits_event(done.id or "", description="my notes", summary="Other")
    elif disturbance == "both sides edited":
        world.todoist.update_task("t1", description="from Todoist")
        world.calendar.now = LATER
        world.calendar.user_edits_event(done.id or "", summary="Other")


@pytest.mark.parametrize(
    ("before", "change", "prefix"),
    [
        ("", {"completed_color": "11"}, "✓ "),
        ("", {"completed_prefix": "[done]"}, "[done] "),
        ("", {"completed_prefix": ""}, ""),
        ("completed_prefix: ''\n", {"completed_prefix": "✓"}, "✓ "),
    ],
)
@pytest.mark.parametrize(
    "disturbance", ["none", "410", "event edit", "both sides edited", "pending echo"]
)
def test_changing_the_completed_color_or_prefix_repaints_every_completed_event_and_reopens_nothing(
    tmp_path: Path, before: str, change: dict[str, str], prefix: str, disturbance: str
) -> None:
    world = World(write_config(tmp_path, before))
    _completed_live_event_and_history_copy(world, settle=disturbance != "pending echo")
    color = change.get("completed_color", "10")

    world.config = replace(world.config, **change)
    _disturb(world, disturbance)
    world.cycle()

    assert {t.id: t.checked for t in world.todoist.tasks()} == {"t1": True, "t2": False}
    assert _by_day(world) == [
        (date(2026, 10, 18), f"{prefix}Water plants", color),
        (TOMORROW_9, f"{prefix}Write report", color),
        (date(2026, 10, 19), "Water the plants", None),
    ]
    _assert_quiet_afterwards(world)


def test_changing_the_completed_color_or_prefix_leaves_events_outside_the_history_window_alone(
    world: World,
) -> None:
    _completed_live_event_and_history_copy(world)
    events = world.calendar.events()
    world.now = NOW + timedelta(days=40)
    world.calendar.writes.clear()

    world.config = replace(world.config, completed_color="11", completed_prefix="[done]")
    world.cycle()

    assert world.calendar.writes == []
    assert world.calendar.events() == events


def test_changing_the_completed_color_or_prefix_repaints_the_history_copies_of_a_deleted_task(
    world: World,
) -> None:
    _completed_live_event_and_history_copy(world)
    world.todoist.delete_task("t2")
    world.cycle()

    world.config = replace(world.config, completed_color="11")
    world.cycle()

    copies = [(e.summary, e.color_id) for e in world.calendar.events() if e.history_copy]
    assert copies == [("✓ Water plants", "11")]
    _assert_quiet_afterwards(world)


def test_upgrading_with_the_default_completed_color_or_prefix_reads_everything_once_and_writes_nothing(
    world: World,
) -> None:
    _completed_live_event_and_history_copy(world)
    events = world.calendar.events()
    # As left by a version whose rules didn't include the completed color and prefix.
    world.store.set_sync_tokens(
        todoist=world.store.sync_token("todoist") or "",
        calendar=world.store.sync_token("calendar") or "",
        rules_fingerprint="before the completed color and prefix were configurable",
        timezone="UTC",
    )
    world.calendar.writes.clear()

    world.cycle()

    assert world.calendar.writes == []
    assert world.calendar.events() == events


def test_a_dry_run_plans_the_repaint_and_changes_nothing(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    _completed_live_event_and_history_copy(world)
    events = world.calendar.events()
    world.config = replace(world.config, completed_color="11", dry_run=True)

    with caplog.at_level(logging.INFO):
        world.cycle()

    assert "dry run: would repaint history copy" in caplog.text
    assert world.calendar.events() == events


def test_completed_events_and_history_copies_take_the_configured_color_and_prefix(
    tmp_path: Path,
) -> None:
    world = World(write_config(tmp_path, "completed_color: tomato\ncompleted_prefix: '[done]'\n"))
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.todoist.add_task("t2", "Water plants", due_date=date(2026, 10, 18), repeat_days=1)
    world.cycle()

    world.todoist.complete_task("t1")
    world.todoist.complete_task("t2")
    world.cycle()

    assert _by_day(world) == [
        (date(2026, 10, 18), "[done] Water plants", "11"),
        (TOMORROW_9, "[done] Write report", "11"),
        (date(2026, 10, 19), "Water plants", None),
    ]
    _assert_quiet_afterwards(world)


def test_an_empty_completed_prefix_leaves_completed_titles_as_they_are(tmp_path: Path) -> None:
    world = World(write_config(tmp_path, "completed_prefix: ''\n"))
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.todoist.complete_task("t1")

    world.cycle()

    [event] = world.calendar.events()
    assert (event.summary, event.color_id) == ("Write report", "10")
    _assert_quiet_afterwards(world)


# -- reminders --


def _reminders(world: World) -> list[tuple[str, bool]]:
    """Each event's title and whether it uses the calendar's default reminders."""
    return sorted((e.summary, e.default_reminders) for e in world.calendar.events())


def test_with_default_reminders_only_open_live_events_use_them(tmp_path: Path) -> None:
    world = World(write_config(tmp_path, "event_reminders: default\n"))

    _completed_live_event_and_history_copy(world)

    assert _reminders(world) == [
        ("Water the plants", True),
        ("✓ Water plants", False),
        ("✓ Write report", False),
    ]


@pytest.mark.parametrize(("before", "after"), [("none", "default"), ("default", "none")])
def test_changing_event_reminders_patches_only_the_open_live_events(
    tmp_path: Path, before: str, after: str
) -> None:
    world = World(write_config(tmp_path, f"event_reminders: {before}\n"))
    _completed_live_event_and_history_copy(world)
    world.calendar.writes.clear()

    world.config = write_config(tmp_path, f"event_reminders: {after}\n")
    world.cycle()

    assert [kind for kind, _ in world.calendar.writes] == ["patch"]
    assert _reminders(world) == [
        ("Water the plants", after == "default"),
        ("✓ Water plants", False),
        ("✓ Write report", False),
    ]
    _assert_quiet_afterwards(world)


@pytest.mark.parametrize("reminders", ["none", "default"])
def test_a_reminder_change_to_a_synced_event_is_overwritten(tmp_path: Path, reminders: str) -> None:
    world = World(write_config(tmp_path, f"event_reminders: {reminders}\n"))
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.cycle()

    _edit_event(world, default_reminders=reminders != "default")
    world.cycle()

    assert _reminders(world) == [("Write report", reminders == "default")]
    _assert_quiet_afterwards(world)


def test_upgrading_with_the_default_reminders_and_new_task_project_writes_nothing(
    world: World,
) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    _user_creates_event(world)
    world.cycle()
    world.cycle()
    tasks, events = world.todoist.tasks(), world.calendar.events()
    # As left by a version without the reminders and new-task project options.
    world.store.set_sync_tokens(
        todoist=world.store.sync_token("todoist") or "",
        calendar=world.store.sync_token("calendar") or "",
        rules_fingerprint="before event_reminders",
        timezone="UTC",
    )
    world.calendar.writes.clear()

    world.cycle()

    assert world.calendar.writes == []
    assert (world.todoist.tasks(), world.calendar.events()) == (tasks, events)


# -- calendar edits update the task --


def _edit_event(world: World, **changes: object) -> None:
    [event] = [e for e in world.calendar.events() if not e.history_copy]
    world.calendar.user_edits_event(event.id or "", **changes)


def _user_creates_event(world: World, summary: str = "Dentist") -> Event:
    """The user creates a one-hour event tomorrow at 9."""
    return world.calendar.user_creates_event(
        summary=summary, start=TOMORROW_9, end=TOMORROW_9 + timedelta(hours=1)
    )


def _only_task(world: World) -> Task:
    [task] = world.todoist.tasks()
    return task


def _assert_quiet_afterwards(world: World) -> None:
    tasks, events = world.todoist.tasks(), world.calendar.events()
    world.calendar.writes.clear()
    world.cycle()
    assert world.todoist.tasks() == tasks
    assert world.calendar.events() == events
    assert world.calendar.writes == []


def test_moving_an_event_moves_the_task(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9, duration_minutes=30)
    world.cycle()

    _edit_event(
        world,
        start=TOMORROW_9 + timedelta(hours=2),
        end=TOMORROW_9 + timedelta(hours=2, minutes=30),
    )
    world.cycle()

    task = _only_task(world)
    assert task.due_datetime == TOMORROW_9 + timedelta(hours=2)
    assert task.duration_minutes == 30
    _assert_quiet_afterwards(world)


def test_resizing_an_event_sets_the_task_duration(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9, duration_minutes=30)
    world.cycle()

    _edit_event(world, end=TOMORROW_9 + timedelta(minutes=90))
    world.cycle()

    task = _only_task(world)
    assert task.due_datetime == TOMORROW_9
    assert task.duration_minutes == 90
    _assert_quiet_afterwards(world)


def test_resizing_an_event_of_a_task_without_duration_sets_one(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.cycle()

    _edit_event(world, end=TOMORROW_9 + timedelta(minutes=15))
    world.cycle()

    assert _only_task(world).duration_minutes == 15
    _assert_quiet_afterwards(world)


def test_moving_an_all_day_event_moves_the_date(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_date=date(2026, 10, 18))
    world.cycle()

    _edit_event(world, start=date(2026, 10, 20), end=date(2026, 10, 21))
    world.cycle()

    task = _only_task(world)
    assert (task.due_date, task.due_datetime) == (date(2026, 10, 20), None)
    _assert_quiet_afterwards(world)


def test_making_an_event_all_day_makes_the_task_date_only(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9, duration_minutes=30)
    world.cycle()

    _edit_event(world, start=date(2026, 10, 18), end=date(2026, 10, 19))
    world.cycle()

    task = _only_task(world)
    assert (task.due_date, task.due_datetime) == (date(2026, 10, 18), None)
    _assert_quiet_afterwards(world)


def test_making_an_event_timed_gives_the_task_a_time_and_duration(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_date=date(2026, 10, 18))
    world.cycle()

    _edit_event(world, start=TOMORROW_9, end=TOMORROW_9 + timedelta(minutes=45))
    world.cycle()

    task = _only_task(world)
    assert (task.due_date, task.due_datetime) == (None, TOMORROW_9)
    assert task.duration_minutes == 45
    _assert_quiet_afterwards(world)


def test_renaming_an_event_renames_the_task(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.cycle()

    _edit_event(world, summary="Write the report")
    world.cycle()

    assert _only_task(world).content == "Write the report"
    _assert_quiet_afterwards(world)


def test_a_check_prefix_typed_into_an_event_title_is_stripped_from_the_task(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.cycle()

    _edit_event(world, summary="✓ Write the report")
    world.cycle()

    assert _only_task(world).content == "Write the report"
    [event] = world.calendar.events()
    assert event.summary == "Write the report"
    _assert_quiet_afterwards(world)


@pytest.mark.parametrize(
    ("config", "typed", "title"),
    [
        ("", "✓Write the report", "Write the report"),
        ("", "✓   Write the report", "Write the report"),
        ("completed_prefix: '[done]'\n", "[done]  Write the report", "Write the report"),
        ("completed_prefix: '[done]'\n", "✓ Write the report", "✓ Write the report"),
        ("completed_prefix: ''\n", "✓ Write the report", "✓ Write the report"),
    ],
)
def test_the_configured_prefix_typed_into_an_event_title_is_stripped_with_the_spaces_after_it(
    tmp_path: Path, config: str, typed: str, title: str
) -> None:
    world = World(write_config(tmp_path, config))
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.cycle()

    _edit_event(world, summary=typed)
    world.cycle()

    assert _only_task(world).content == title
    [event] = world.calendar.events()
    assert event.summary == title
    _assert_quiet_afterwards(world)


def test_moving_the_event_of_a_recurring_task_keeps_it_recurring(world: World) -> None:
    world.todoist.add_task("t1", "Water plants", due_datetime=TOMORROW_9, repeat_days=1)
    world.cycle()

    _edit_event(world, start=TOMORROW_9 + timedelta(hours=3), end=TOMORROW_9 + timedelta(hours=4))
    world.cycle()

    task = _only_task(world)
    assert task.is_recurring
    assert task.due_datetime == TOMORROW_9 + timedelta(hours=3)
    _assert_quiet_afterwards(world)


def test_a_calendar_edit_keeps_the_events_generated_description(world: World) -> None:
    world.todoist.add_task(
        "t1", "Write report", due_datetime=TOMORROW_9, description="Use the Q3 numbers."
    )
    world.cycle()
    [synced] = world.calendar.events()

    _edit_event(world, summary="Write the report", description="My own notes")
    world.cycle()

    [event] = world.calendar.events()
    assert event.description == synced.description
    _assert_quiet_afterwards(world)


def test_dry_run_logs_the_planned_task_update_and_changes_nothing(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    world = World(write_config(tmp_path, ""))
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.cycle()
    _edit_event(world, summary="Write the report")
    world.config = replace(world.config, dry_run=True)
    tasks_before = world.todoist.tasks()

    with caplog.at_level(logging.INFO):
        world.cycle()

    assert "Write the report" in caplog.text
    assert world.todoist.tasks() == tasks_before


def test_description_edit_to_a_completed_event_is_still_overwritten(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.cycle()
    world.todoist.complete_task("t1")
    world.cycle()
    [synced] = world.calendar.events()

    _edit_event(world, description="My own notes")
    world.cycle()

    [event] = world.calendar.events()
    assert event.description == synced.description


# -- creating events in the calendar --


def test_a_new_timed_event_creates_an_inbox_task_and_is_mapped(world: World) -> None:
    created = world.calendar.user_creates_event(
        summary="Dentist", start=TOMORROW_9, end=TOMORROW_9 + timedelta(minutes=45)
    )

    world.cycle()

    task = _only_task(world)
    assert (task.content, task.due_datetime, task.duration_minutes) == ("Dentist", TOMORROW_9, 45)
    assert task.project_id == "inbox"
    [event] = world.calendar.events()
    assert event.id == created.id
    assert event.todoist_id == task.id


def test_a_new_all_day_event_creates_a_date_only_task(world: World) -> None:
    world.calendar.user_creates_event(
        summary="Holiday", start=date(2026, 10, 20), end=date(2026, 10, 21)
    )

    world.cycle()

    task = _only_task(world)
    assert (task.due_date, task.due_datetime) == (date(2026, 10, 20), None)


def test_later_cycles_treat_a_created_event_as_a_normal_one(world: World) -> None:
    world.calendar.user_creates_event(
        summary="Dentist", start=TOMORROW_9, end=TOMORROW_9 + timedelta(minutes=45)
    )
    world.cycle()
    events = world.calendar.events()
    assert "Project: Inbox" in events[0].description
    tasks = world.todoist.tasks()
    world.calendar.writes.clear()

    world.cycle()

    assert world.todoist.tasks() == tasks
    assert world.calendar.events() == events
    assert world.calendar.writes == []

    world.calendar.user_edits_event(events[0].id or "", summary="Dentist!")
    world.cycle()
    assert _only_task(world).content == "Dentist!"
    assert len(world.todoist.tasks()) == 1


def test_a_cycle_that_fails_after_the_task_was_created_is_retried(world: World) -> None:
    _user_creates_event(world)
    world.calendar.failing_patch_tasks = {"new1"}
    with pytest.raises(CalendarUnavailable):
        world.cycle()

    world.calendar.failing_patch_tasks = set()
    world.cycle()

    assert [e.todoist_id for e in world.calendar.events()] == [_only_task(world).id]


def test_dry_run_logs_the_planned_task_creation_and_changes_nothing(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    world = World(write_config(tmp_path, "dry_run: true\n"))
    _user_creates_event(world)

    with caplog.at_level(logging.INFO):
        world.cycle()

    assert "create task 'Dentist' in 'Inbox'" in caplog.text
    assert world.todoist.tasks() == []
    assert [e.todoist_id for e in world.calendar.events()] == [None]


def test_a_new_zero_length_event_creates_a_task_without_duration(world: World) -> None:
    world.calendar.user_creates_event(summary="Ping", start=TOMORROW_9, end=TOMORROW_9)

    world.cycle()

    assert _only_task(world).duration_minutes is None


def test_a_new_event_older_than_the_history_window_creates_no_task(world: World) -> None:
    old = NOW - timedelta(days=31)
    world.calendar.user_creates_event(summary="Old timed", start=old, end=old + timedelta(hours=1))
    world.calendar.user_creates_event(
        summary="Old all-day", start=old.date(), end=old.date() + timedelta(days=1)
    )
    recent = NOW - timedelta(days=29)
    world.calendar.user_creates_event(
        summary="Recent", start=recent, end=recent + timedelta(hours=1)
    )

    world.cycle()

    assert [t.content for t in world.todoist.tasks()] == ["Recent"]


def test_a_new_event_creates_its_task_in_the_configured_project(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    world = World(write_config(tmp_path, "new_task_project: Calendar\n"))
    world.todoist.add_project("cal", "Calendar")
    _user_creates_event(world)

    with caplog.at_level(logging.INFO):
        world.cycle()

    assert _only_task(world).project_id == "cal"
    assert "'Calendar'" in caplog.text
    [event] = world.calendar.events()
    assert "Project: Calendar" in event.description
    _assert_quiet_afterwards(world)


@pytest.mark.parametrize(
    ("config", "problem"),
    [
        ("new_task_project: Calendar\n", "no project"),
        ("new_task_project: Work\n", "2 projects"),
        ("new_task_project: Errands\nexclude_projects: [Private]\n", "excluded"),
    ],
)
def test_a_new_task_project_that_is_missing_ambiguous_or_excluded_fails_the_cycle_without_writes(
    tmp_path: Path, config: str, problem: str
) -> None:
    world = World(write_config(tmp_path, config))
    world.todoist.add_project("w1", "Work")
    world.todoist.add_project("w2", "Work")
    world.todoist.add_project("p", "Private")
    world.todoist.add_project("e", "Errands", parent_id="p")
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    _user_creates_event(world)

    with pytest.raises(NewTaskProjectError, match=problem):
        world.cycle()

    assert [t.id for t in world.todoist.tasks()] == ["t1"]
    assert [e.todoist_id for e in world.calendar.events()] == [None]
    assert world.calendar.writes == []

    world.todoist.add_project("ok", "Calendar Tasks")
    world.config = write_config(tmp_path, "new_task_project: Calendar Tasks\n")
    world.cycle()

    assert sorted((t.content, t.project_id) for t in world.todoist.tasks()) == [
        ("Dentist", "ok"),
        ("Write report", "inbox"),
    ]
    assert sorted(e.todoist_id or "" for e in world.calendar.events()) == ["new1", "t1"]


def test_a_new_task_project_that_was_renamed_fails_the_next_cycle(
    tmp_path: Path,
) -> None:
    world = World(write_config(tmp_path, "new_task_project: Calendar\n"))
    world.todoist.add_project("cal", "Calendar")
    _user_creates_event(world)
    world.cycle()

    world.todoist.add_project("cal", "Appointments")
    _user_creates_event(world, "Haircut")

    with pytest.raises(NewTaskProjectError, match="no project"):
        world.cycle()
    assert [t.content for t in world.todoist.tasks()] == ["Dentist"]


def test_with_task_creation_off_a_new_event_gets_no_task_and_is_left_alone(
    tmp_path: Path,
) -> None:
    world = World(
        write_config(
            tmp_path, "create_tasks_from_events: false\nnew_task_project: Does not exist\n"
        )
    )
    created = _user_creates_event(world)

    world.cycle()
    world.calendar.user_edits_event(created.id or "", summary="Dentist at 9")
    world.cycle()

    assert world.todoist.tasks() == []
    assert world.calendar.writes == []
    [event] = world.calendar.events()
    assert (event.summary, event.todoist_id) == ("Dentist at 9", None)


def test_a_new_event_creates_its_task_in_the_todoist_inbox_whatever_it_is_called(
    world: World,
) -> None:
    world.todoist.rename_project("inbox", "Eingang")
    world.todoist.add_project("mine", "Inbox")
    _user_creates_event(world)

    world.cycle()

    assert _only_task(world).project_id == "inbox"


def test_a_missing_new_task_project_fails_even_a_cycle_without_new_events(
    tmp_path: Path,
) -> None:
    world = World(write_config(tmp_path, "new_task_project: Calendar\n"))
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)

    with pytest.raises(NewTaskProjectError, match="no project"):
        world.cycle()

    assert world.calendar.events() == []


# -- color and locked events --


def test_giving_an_open_event_the_completed_color_completes_the_task(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.cycle()

    _edit_event(world, color_id="10")
    world.cycle()

    assert _only_task(world).checked
    [event] = world.calendar.events()
    assert (event.summary, event.color_id) == ("✓ Write report", "10")
    _assert_quiet_afterwards(world)


def test_after_a_color_change_the_new_color_completes_a_task_and_the_old_one_does_not(
    world: World,
) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.cycle()
    world.config = replace(world.config, completed_color="11")
    world.cycle()

    _edit_event(world, color_id="10")
    world.cycle()
    assert not _only_task(world).checked

    _edit_event(world, color_id="11")
    world.cycle()
    assert _only_task(world).checked
    [event] = world.calendar.events()
    assert (event.summary, event.color_id) == ("✓ Write report", "11")
    _assert_quiet_afterwards(world)


def test_the_completed_color_together_with_a_move_applies_both(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.cycle()

    _edit_event(
        world,
        color_id="10",
        start=TOMORROW_9 + timedelta(hours=2),
        end=TOMORROW_9 + timedelta(hours=3),
    )
    world.cycle()

    task = _only_task(world)
    assert task.checked and task.due_datetime == TOMORROW_9 + timedelta(hours=2)
    _assert_quiet_afterwards(world)


def test_changing_a_completed_events_color_away_from_the_completed_color_reopens_the_task(
    world: World,
) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.cycle()
    world.todoist.complete_task("t1")
    world.cycle()

    _edit_event(world, color_id="11")
    world.cycle()

    assert not _only_task(world).checked
    [event] = world.calendar.events()
    assert (event.summary, event.color_id) == ("Write report", None)
    _assert_quiet_afterwards(world)


def test_removing_a_completed_events_color_reopens_the_task(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.cycle()
    world.todoist.complete_task("t1")
    world.cycle()

    _edit_event(world, color_id=None)
    world.cycle()

    assert not _only_task(world).checked


def test_moving_renaming_or_resizing_a_completed_event_is_undone(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9, duration_minutes=30)
    world.cycle()
    world.todoist.complete_task("t1")
    world.cycle()
    [synced] = world.calendar.events()
    task_before = _only_task(world)

    _edit_event(
        world,
        summary="Other",
        start=TOMORROW_9 + timedelta(hours=1),
        end=TOMORROW_9 + timedelta(hours=4),
    )
    world.cycle()

    assert _only_task(world) == task_before
    [event] = world.calendar.events()
    assert (event.summary, event.start, event.end, event.color_id) == (
        synced.summary,
        synced.start,
        synced.end,
        "10",
    )
    _assert_quiet_afterwards(world)


def test_the_completed_color_on_a_recurring_event_completes_an_occurrence(world: World) -> None:
    world.todoist.add_task("t1", "Water plants", due_datetime=TOMORROW_9, repeat_days=1)
    world.cycle()

    _edit_event(world, color_id="10")
    world.cycle()
    world.cycle()

    assert _by_day(world) == [
        (TOMORROW_9, "✓ Water plants", "10"),
        (TOMORROW_9 + timedelta(days=1), "Water plants", None),
    ]
    assert not _only_task(world).checked
    _assert_quiet_afterwards(world)


def test_dry_run_logs_the_planned_completion_and_changes_nothing(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    world = World(write_config(tmp_path, ""))
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.cycle()
    _edit_event(world, color_id="10")
    world.config = replace(world.config, dry_run=True)
    tasks_before = world.todoist.tasks()

    with caplog.at_level(logging.INFO):
        world.cycle()

    assert world.todoist.tasks() == tasks_before
    assert "dry run: would complete task t1" in caplog.text


def test_the_completed_color_with_a_move_on_a_recurring_event_leaves_the_history_copy_at_the_moved_date(
    world: World,
) -> None:
    world.todoist.add_task("t1", "Water plants", due_datetime=TOMORROW_9, repeat_days=1)
    world.cycle()
    moved = TOMORROW_9 + timedelta(hours=2)

    _edit_event(world, color_id="10", start=moved, end=moved + timedelta(minutes=30))
    world.cycle()
    world.cycle()

    assert _by_day(world) == [
        (moved, "✓ Water plants", "10"),
        (moved + timedelta(days=1), "Water plants", None),
    ]
    _assert_quiet_afterwards(world)


def test_switching_a_completed_event_to_all_day_is_undone(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.cycle()
    world.todoist.complete_task("t1")
    world.cycle()
    [synced] = world.calendar.events()
    task_before = _only_task(world)

    _edit_event(world, start=TOMORROW_9.date(), end=TOMORROW_9.date() + timedelta(days=1))
    world.cycle()

    assert _only_task(world) == task_before
    [event] = world.calendar.events()
    assert (event.start, event.end) == (synced.start, synced.end)
    _assert_quiet_afterwards(world)


def test_the_snapshot_of_a_completed_task_keeps_todoists_completed_at(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.cycle()
    world.todoist.now = NOW + timedelta(minutes=5)

    _edit_event(world, color_id="10")
    world.now = NOW + timedelta(minutes=9)
    world.cycle()

    snapshot = world.store.synced()["t1"].task
    assert snapshot.completed_at == NOW + timedelta(minutes=5)


# -- conflict resolution --

EARLIER = NOW + timedelta(minutes=10)
LATER_THAN_EARLIER = NOW + timedelta(minutes=20)


def _conflict(world: World, *, todoist_at: datetime, calendar_at: datetime) -> None:
    """Both sides changed the task `t1` and its event since the last sync."""
    world.todoist.now = todoist_at
    world.calendar.now = calendar_at


def test_both_sides_moved_and_todoist_is_newer_so_the_event_is_overwritten(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9, duration_minutes=30)
    world.cycle()

    _conflict(world, todoist_at=LATER_THAN_EARLIER, calendar_at=EARLIER)
    _edit_event(world, start=TOMORROW_9 + timedelta(hours=2), end=TOMORROW_9 + timedelta(hours=3))
    world.todoist.update_task("t1", due_datetime=TOMORROW_9 + timedelta(hours=5))
    world.cycle()

    assert _only_task(world).due_datetime == TOMORROW_9 + timedelta(hours=5)
    [event] = world.calendar.events()
    assert event.start == TOMORROW_9 + timedelta(hours=5)
    _assert_quiet_afterwards(world)


def test_both_sides_moved_and_the_calendar_is_newer_so_the_task_is_updated(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9, duration_minutes=30)
    world.cycle()

    _conflict(world, todoist_at=EARLIER, calendar_at=LATER_THAN_EARLIER)
    world.todoist.update_task("t1", due_datetime=TOMORROW_9 + timedelta(hours=5))
    _edit_event(world, start=TOMORROW_9 + timedelta(hours=2), end=TOMORROW_9 + timedelta(hours=3))
    world.cycle()

    assert _only_task(world).due_datetime == TOMORROW_9 + timedelta(hours=2)
    [event] = world.calendar.events()
    assert event.start == TOMORROW_9 + timedelta(hours=2)
    _assert_quiet_afterwards(world)


def test_a_calendar_rename_that_is_newer_keeps_a_todoist_description_change(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.cycle()

    _conflict(world, todoist_at=EARLIER, calendar_at=LATER_THAN_EARLIER)
    world.todoist.update_task("t1", description="Notes")
    _edit_event(world, summary="Write the report")
    world.cycle()

    task = _only_task(world)
    assert (task.content, task.description) == ("Write the report", "Notes")
    [event] = world.calendar.events()
    assert event.summary == "Write the report"
    assert "Notes" in event.description
    _assert_quiet_afterwards(world)


def test_todoist_completing_beats_an_older_calendar_move(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9, duration_minutes=30)
    world.cycle()

    _conflict(world, todoist_at=LATER_THAN_EARLIER, calendar_at=EARLIER)
    _edit_event(world, start=TOMORROW_9 + timedelta(hours=2), end=TOMORROW_9 + timedelta(hours=3))
    world.todoist.complete_task("t1")
    world.cycle()

    task = _only_task(world)
    assert task.checked and task.due_datetime == TOMORROW_9
    [event] = world.calendar.events()
    assert (event.summary, event.start, event.color_id) == ("✓ Write report", TOMORROW_9, "10")
    _assert_quiet_afterwards(world)


def test_a_newer_completed_color_beats_an_older_todoist_move(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9, duration_minutes=30)
    world.cycle()

    _conflict(world, todoist_at=EARLIER, calendar_at=LATER_THAN_EARLIER)
    world.todoist.update_task("t1", due_datetime=TOMORROW_9 + timedelta(hours=5))
    _edit_event(world, color_id="10")
    world.cycle()

    task = _only_task(world)
    assert task.checked and task.due_datetime == TOMORROW_9 + timedelta(hours=5)
    [event] = world.calendar.events()
    assert (event.summary, event.start, event.color_id) == (
        "✓ Write report",
        TOMORROW_9 + timedelta(hours=5),
        "10",
    )
    _assert_quiet_afterwards(world)


def test_a_newer_todoist_move_beats_an_older_completed_color(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9, duration_minutes=30)
    world.cycle()

    _conflict(world, todoist_at=LATER_THAN_EARLIER, calendar_at=EARLIER)
    _edit_event(world, color_id="10")
    world.todoist.update_task("t1", due_datetime=TOMORROW_9 + timedelta(hours=5))
    world.cycle()

    assert not _only_task(world).checked
    [event] = world.calendar.events()
    assert (event.summary, event.start, event.color_id) == (
        "Write report",
        TOMORROW_9 + timedelta(hours=5),
        None,
    )
    _assert_quiet_afterwards(world)


def test_a_newer_color_change_reopens_a_task_that_todoist_moved_while_completed(
    world: World,
) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9, duration_minutes=30)
    world.cycle()
    world.todoist.complete_task("t1")
    world.cycle()

    _conflict(world, todoist_at=EARLIER, calendar_at=LATER_THAN_EARLIER)
    world.todoist.update_task("t1", due_datetime=TOMORROW_9 + timedelta(hours=5))
    _edit_event(world, color_id=None)
    world.cycle()

    assert not _only_task(world).checked
    [event] = world.calendar.events()
    assert (event.summary, event.color_id) == ("Write report", None)
    _assert_quiet_afterwards(world)


def test_an_edit_to_a_description_does_not_win_a_conflict(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.cycle()

    _conflict(world, todoist_at=EARLIER, calendar_at=LATER_THAN_EARLIER)
    world.todoist.update_task("t1", due_datetime=TOMORROW_9 + timedelta(hours=5))
    _edit_event(world, description="mine")
    world.cycle()

    assert _only_task(world).due_datetime == TOMORROW_9 + timedelta(hours=5)
    [event] = world.calendar.events()
    assert event.start == TOMORROW_9 + timedelta(hours=5)
    assert event.description != "mine"
    _assert_quiet_afterwards(world)


def test_a_newer_calendar_move_to_the_time_todoist_already_has_keeps_that_time(
    world: World,
) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9, duration_minutes=30)
    world.cycle()

    _conflict(world, todoist_at=EARLIER, calendar_at=LATER_THAN_EARLIER)
    world.todoist.update_task("t1", due_datetime=TOMORROW_9 + timedelta(hours=2))
    _edit_event(
        world,
        start=TOMORROW_9 + timedelta(hours=2),
        end=TOMORROW_9 + timedelta(hours=2, minutes=30),
    )
    world.cycle()

    assert _only_task(world).due_datetime == TOMORROW_9 + timedelta(hours=2)
    [event] = world.calendar.events()
    assert event.start == TOMORROW_9 + timedelta(hours=2)
    _assert_quiet_afterwards(world)


def test_a_newer_calendar_move_of_an_event_whose_task_was_completed_in_todoist_keeps_it_completed(
    world: World,
) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9, duration_minutes=30)
    world.cycle()

    _conflict(world, todoist_at=EARLIER, calendar_at=LATER_THAN_EARLIER)
    world.todoist.complete_task("t1")
    _edit_event(world, start=TOMORROW_9 + timedelta(hours=2), end=TOMORROW_9 + timedelta(hours=3))
    world.cycle()

    task = _only_task(world)
    assert task.checked and task.due_datetime == TOMORROW_9 + timedelta(hours=2)
    [event] = world.calendar.events()
    assert (event.summary, event.color_id) == ("✓ Write report", "10")
    _assert_quiet_afterwards(world)


# -- recovery --


def test_an_event_deleted_while_the_sync_token_was_gone_removes_the_tasks_date(
    world: World,
) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.todoist.add_task("t2", "Call Anna", due_datetime=TOMORROW_9 + timedelta(hours=2))
    world.cycle()
    [report] = [e for e in world.calendar.events() if e.todoist_id == "t1"]
    world.calendar.user_deletes_event(report.id or "")
    world.calendar.expire_sync_tokens()

    world.cycle()

    tasks = {t.id: t for t in world.todoist.tasks()}
    assert tasks["t1"].due_datetime is None and tasks["t1"].due_date is None
    assert tasks["t2"].due_datetime == TOMORROW_9 + timedelta(hours=2)
    assert [e.todoist_id for e in world.calendar.events()] == ["t2"]
    _assert_quiet_afterwards(world)


def test_edits_made_while_the_sync_token_was_gone_are_still_read(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9, duration_minutes=30)
    world.cycle()
    _edit_event(world, start=TOMORROW_9 + timedelta(hours=2), end=TOMORROW_9 + timedelta(hours=3))
    world.calendar.expire_sync_tokens()

    world.cycle()

    assert _only_task(world).due_datetime == TOMORROW_9 + timedelta(hours=2)
    _assert_quiet_afterwards(world)


def test_a_task_changed_after_the_last_write_keeps_its_date_when_its_event_was_deleted_unseen(
    world: World,
) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.cycle()
    [event] = world.calendar.events()
    world.calendar.user_deletes_event(event.id or "")
    world.calendar.expire_sync_tokens()
    world.todoist.now = LATER
    world.todoist.update_task("t1", content="Write the report")

    world.cycle()

    task = _only_task(world)
    assert task.due_datetime == TOMORROW_9
    [new_event] = world.calendar.events()
    assert new_event.summary == "Write the report"
    _assert_quiet_afterwards(world)


def _lose_state(world: World) -> None:
    world.store = StateStore.open(":memory:")


def test_a_lost_state_store_adopts_the_existing_events_instead_of_recreating_them(
    world: World,
) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.todoist.add_task("t2", "Pay rent", due_date=date(2026, 10, 20))
    world.cycle()
    tasks, events = world.todoist.tasks(), world.calendar.events()
    _lose_state(world)
    world.calendar.writes.clear()

    world.cycle()

    assert world.calendar.writes == []
    assert world.calendar.events() == events
    assert world.todoist.tasks() == tasks
    _assert_quiet_afterwards(world)


def test_after_a_rebuild_the_adopted_events_are_synced_both_ways(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9, duration_minutes=30)
    world.cycle()
    _lose_state(world)
    world.cycle()

    _edit_event(world, start=TOMORROW_9 + timedelta(hours=2), end=TOMORROW_9 + timedelta(hours=3))
    world.cycle()
    assert _only_task(world).due_datetime == TOMORROW_9 + timedelta(hours=2)

    world.todoist.update_task("t1", content="Write the report")
    world.cycle()
    [event] = world.calendar.events()
    assert event.summary == "Write the report"
    _assert_quiet_afterwards(world)


def test_a_rebuild_overwrites_an_event_that_differs_from_its_task(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.cycle()
    _edit_event(world, summary="Edited while the state was lost")
    _lose_state(world)

    world.cycle()

    [event] = world.calendar.events()
    assert event.summary == "Write report"
    assert _only_task(world).content == "Write report"
    _assert_quiet_afterwards(world)


def test_a_rebuild_recognizes_history_copies(world: World) -> None:
    world.todoist.add_task("t1", "Water plants", due_datetime=TOMORROW_9, repeat_days=1)
    world.cycle()
    world.todoist.now = LATER
    world.todoist.complete_task("t1")
    world.cycle()
    events = world.calendar.events()
    assert len(events) == 2
    _lose_state(world)
    world.calendar.writes.clear()

    world.cycle()

    assert world.calendar.writes == []
    assert world.calendar.events() == events
    # A copy that is recognized is restored when edited, and no second one appears.
    [copy] = [e for e in world.calendar.events() if e.history_copy]
    world.calendar.user_edits_event(copy.id or "", summary="Mine")
    world.cycle()
    assert sorted(e.summary for e in world.calendar.events()) == ["Water plants", "✓ Water plants"]
    _assert_quiet_afterwards(world)


def test_a_rebuild_leaves_no_event_for_a_task_that_should_have_none(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.cycle()
    world.todoist.remove_due_date("t1")
    _lose_state(world)

    world.cycle()

    assert world.calendar.events() == []
    _assert_quiet_afterwards(world)


def test_a_rebuild_treats_events_without_a_task_id_as_new(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.cycle()
    _user_creates_event(world)
    _lose_state(world)

    world.cycle()

    assert sorted(t.content for t in world.todoist.tasks()) == ["Dentist", "Write report"]
    assert sorted(e.summary for e in world.calendar.events()) == ["Dentist", "Write report"]
    _assert_quiet_afterwards(world)


def test_a_rebuild_in_dry_run_logs_the_adoption_and_changes_nothing(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.cycle()
    events = world.calendar.events()
    _lose_state(world)
    world.config = replace(world.config, dry_run=True)
    world.calendar.writes.clear()

    with caplog.at_level(logging.INFO):
        world.cycle()

    assert "adopt event" in caplog.text
    assert "insert event" not in caplog.text
    assert world.calendar.events() == events
    assert world.calendar.writes == []
    assert world.store.mappings() == {}


def _planned_writes(caplog: pytest.LogCaptureFixture) -> list[str]:
    writes = [
        r.getMessage().removeprefix("dry run: would ")
        for r in caplog.records
        if r.name.endswith(".writes")
    ]
    caplog.clear()
    return writes


def test_a_rebuild_plans_the_same_writes_in_a_dry_run_as_live_for_an_edited_history_copy(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    world.todoist.add_task("t1", "Water plants", due_datetime=TOMORROW_9, repeat_days=1)
    world.cycle()
    world.todoist.now = LATER
    world.todoist.complete_task("t1")
    world.cycle()
    [copy] = [e for e in world.calendar.events() if e.history_copy]
    _lose_state(world)
    world.calendar.user_edits_event(copy.id or "", summary="Mine")

    with caplog.at_level(logging.INFO):
        world.config = replace(world.config, dry_run=True)
        world.cycle()
        planned = _planned_writes(caplog)
        world.config = replace(world.config, dry_run=False)
        world.cycle()
        performed = _planned_writes(caplog)

    assert any("adopt event" in write for write in planned)
    assert planned == performed


def test_an_edited_history_copy_with_a_duplicate_plans_the_same_writes_in_a_dry_run_as_live(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    world.todoist.add_task("t1", "Water plants", due_datetime=TOMORROW_9, repeat_days=1)
    world.cycle()
    world.todoist.now = LATER
    world.todoist.complete_task("t1")
    world.cycle()
    [copy] = [e for e in world.calendar.events() if e.history_copy]
    # Duplicating the copy in the calendar keeps its task id and marker.
    world.calendar.user_creates_event(
        summary=copy.summary, start=copy.start, end=copy.end, todoist_id="t1", history_copy=True
    )
    world.calendar.user_edits_event(copy.id or "", summary="Mine")

    with caplog.at_level(logging.INFO):
        world.config = replace(world.config, dry_run=True)
        world.cycle()
        planned = _planned_writes(caplog)
        world.config = replace(world.config, dry_run=False)
        world.cycle()
        performed = _planned_writes(caplog)

    assert any("restore edited history copy" in write for write in planned)
    assert planned == performed


def test_a_retried_cycle_adopts_an_event_inserted_before_its_mapping_was_recorded(
    world: World,
) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    # The insert succeeded, but the cycle died before recording it.
    world.calendar.insert_event(EventContent(world.config, Names()).live_event(_only_task(world)))

    world.cycle()

    [event] = world.calendar.events()
    assert event.todoist_id == "t1"
    _assert_quiet_afterwards(world)


@pytest.mark.parametrize("token_expired", [False, True])
def test_a_state_store_refuses_another_calendar(world: World, token_expired: bool) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.cycle()
    tasks_before = world.todoist.tasks()
    world.calendar = FakeCalendar(now=NOW, calendar_id="new@group.calendar.google.com")
    if token_expired:
        world.calendar.expire_sync_tokens()

    with pytest.raises(StateMismatch) as refused:
        world.cycle()

    assert "todoist@group.calendar.google.com" in str(refused.value)
    assert "new@group.calendar.google.com" in str(refused.value)
    assert "Starting over" in str(refused.value)
    assert world.calendar.writes == []
    assert world.todoist.tasks() == tasks_before


def test_a_state_store_refuses_another_todoist_account(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.cycle()
    events_before = world.calendar.events()
    world.calendar.writes.clear()
    world.todoist = FakeTodoist(now=NOW, user_id="2002")
    world.todoist.add_task("t9", "Someone else's task", due_datetime=TOMORROW_9)
    tasks_before = world.todoist.tasks()

    with pytest.raises(StateMismatch) as refused:
        world.cycle()

    assert "Todoist account 1001" in str(refused.value)
    assert "account 2002" in str(refused.value)
    assert world.todoist.tasks() == tasks_before
    assert "Starting over" in str(refused.value)
    assert world.calendar.writes == []
    assert world.calendar.events() == events_before


def test_a_state_store_from_before_the_identity_was_recorded_takes_on_the_configured_one(
    world: World, tmp_path: Path
) -> None:
    path = str(tmp_path / "state.sqlite")
    world.store = StateStore.open(path)
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.cycle()
    # A store from before the identity was recorded has no identity table.
    with sqlite3.connect(path) as conn:
        conn.execute("DROP TABLE identity")
    world.store = StateStore.open(path)
    world.todoist.update_task("t1", content="Write the report")

    world.cycle()

    [event] = world.calendar.events()
    assert event.summary == "Write the report"
    world.calendar = FakeCalendar(now=NOW, calendar_id="new@group.calendar.google.com")
    with pytest.raises(StateMismatch):
        world.cycle()


def test_a_first_cycle_that_fails_partway_still_ties_the_state_to_its_calendar(
    world: World,
) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.todoist.add_task("t2", "Call Anna", due_datetime=TOMORROW_9)
    world.calendar.failing_tasks = {"t2"}
    with pytest.raises(CalendarUnavailable):
        world.cycle()
    world.calendar = FakeCalendar(now=NOW, calendar_id="new@group.calendar.google.com")

    with pytest.raises(StateMismatch):
        world.cycle()


def test_a_state_store_names_both_sides_when_both_differ(world: World) -> None:
    world.cycle()
    world.calendar = FakeCalendar(now=NOW, calendar_id="new@group.calendar.google.com")
    world.todoist = FakeTodoist(now=NOW, user_id="2002")

    with pytest.raises(StateMismatch) as refused:
        world.cycle()

    assert "new@group.calendar.google.com" in str(refused.value)
    assert "account 2002" in str(refused.value)


def test_a_dry_run_refuses_another_calendar_too(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.cycle()
    world.config = replace(world.config, dry_run=True)
    world.calendar = FakeCalendar(now=NOW, calendar_id="new@group.calendar.google.com")

    with pytest.raises(StateMismatch):
        world.cycle()


def test_a_dry_run_records_no_identity(world: World) -> None:
    world.config = replace(world.config, dry_run=True)
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.cycle()
    world.config = replace(world.config, dry_run=False)
    world.calendar = FakeCalendar(now=NOW, calendar_id="new@group.calendar.google.com")

    world.cycle()

    [event] = world.calendar.events()
    assert event.todoist_id == "t1"


def _sync_tasks(world: World, count: int) -> None:
    for n in range(count):
        world.todoist.add_task(f"t{n}", f"Task {n}", due_datetime=TOMORROW_9)
    world.cycle()


def _user_deletes_events_unreported(world: World, count: int) -> None:
    """Delete the events of the first `count` tasks, then expire the sync
    tokens, so the deletions show only as events missing from a full listing."""
    events = {e.todoist_id: e for e in world.calendar.events()}
    for n in range(count):
        world.calendar.user_deletes_event(events[f"t{n}"].id or "")
    world.calendar.expire_sync_tokens()


def _undated(world: World) -> list[str]:
    return sorted(t.id for t in world.todoist.tasks() if t.due_datetime is None)


def test_a_full_listing_missing_most_mapped_events_removes_no_due_date(world: World) -> None:
    _sync_tasks(world, 10)
    _user_deletes_events_unreported(world, 6)
    world.calendar.writes.clear()

    with pytest.raises(MassDeletion) as refused:
        world.cycle()

    assert "6 of 10" in str(refused.value)
    assert "Starting over" in str(refused.value)
    assert _undated(world) == []
    assert world.calendar.writes == []


@pytest.mark.parametrize(("synced", "deleted"), [(40, 3), (10, 5), (9, 5)])
def test_a_full_listing_missing_few_mapped_events_removes_their_due_dates(
    world: World, synced: int, deleted: int
) -> None:
    _sync_tasks(world, synced)
    _user_deletes_events_unreported(world, deleted)

    world.cycle()

    assert _undated(world) == sorted(f"t{n}" for n in range(deleted))


def test_a_recurring_task_counts_once_and_missing_history_copies_not_at_all(
    world: World,
) -> None:
    for n in range(10):
        world.todoist.add_task(f"t{n}", f"Task {n}", due_datetime=TOMORROW_9, repeat_days=1)
    world.cycle()
    world.todoist.now = LATER
    for n in range(10):
        world.todoist.complete_task(f"t{n}")
    world.cycle()
    copies = [e for e in world.calendar.events() if e.history_copy]
    assert len(copies) == 10
    for copy in copies:
        world.calendar.user_deletes_event(copy.id or "")
    _user_deletes_events_unreported(world, 5)

    world.cycle()

    assert _undated(world) == sorted(f"t{n}" for n in range(5))


def _debug_lines(caplog: pytest.LogCaptureFixture, module: str) -> list[str]:
    return [
        r.getMessage()
        for r in caplog.records
        if r.name == f"todoist_gcal_sync.{module}" and r.levelno == logging.DEBUG
    ]


def test_debug_log_says_how_each_side_was_read_and_why(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)

    with caplog.at_level(logging.DEBUG):
        world.cycle()
        world.todoist.update_task("t1", content="Write the report")
        world.cycle()
        world.todoist.timezone = "Asia/Tokyo"
        world.calendar.expire_sync_tokens()
        world.cycle()
        world.config = replace(world.config, exclude_label="skip")
        world.cycle()

    assert _debug_lines(caplog, "reads") == [
        "Todoist: full read (no sync token yet): 1 task",
        "calendar: full listing (no sync token yet): 0 events",
        "Todoist: incremental read: 1 task",
        "calendar: incremental listing: 1 event, 0 deletions",
        "Todoist: full read (the account's time zone changed from UTC to Asia/Tokyo): 1 task",
        "calendar: full listing (the sync token expired): 1 event",
        "Todoist: full read (the rules changed): 1 task",
        "calendar: incremental listing: 0 events, 0 deletions",
    ]


def test_debug_log_gives_the_outcome_of_each_sync_item(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=TOMORROW_9)
    world.todoist.add_task("t2", "Private", due_datetime=TOMORROW_9, labels=("nocal",))
    world.todoist.add_task("t3", "Someday")
    world.todoist.add_task("t4", "Old", due_datetime=TOMORROW_9)
    world.todoist.complete_task("t4")

    with caplog.at_level(logging.DEBUG):
        world.cycle()
        world.now += timedelta(days=31)
        world.todoist.update_task("t4", content="Old, renamed")
        world.cycle()
        _edit_event_of(world, "t1", description="My own notes")
        world.cycle()

    assert _debug_lines(caplog, "engine") == [
        "task t1, changed in Todoist: 1 write",
        "task t2, changed in Todoist: no writes, the task is excluded",
        "task t3, changed in Todoist: no writes, the task has no date",
        "task t4, changed in Todoist: 1 write",
        "task t1, changed in the calendar: no writes, echo of our own write",
        (
            "task t4, changed in Todoist and the calendar: no writes,"
            " completed before the history window"
        ),
        "task t1, changed in the calendar: 1 write",
    ]


def _edit_event_of(world: World, task_id: str, **changes: object) -> None:
    [event] = [e for e in world.calendar.events() if e.todoist_id == task_id]
    world.calendar.user_edits_event(event.id or "", **changes)
