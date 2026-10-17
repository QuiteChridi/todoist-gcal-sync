import logging
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from fakes import CalendarUnavailable, FakeCalendar, FakeTodoist
from todoist_gcal_sync.config import Config, load_config
from todoist_gcal_sync.engine import run_cycle
from todoist_gcal_sync.state import StateStore

NOW = datetime(2026, 10, 17, 8, 0, tzinfo=UTC)


class World:
    """Both services, the state store and the config, wired into one cycle."""

    def __init__(self, config: Config) -> None:
        self.config = config
        self.todoist = FakeTodoist(now=NOW)
        self.calendar = FakeCalendar(now=NOW)
        self.store = StateStore.open(":memory:")

    def cycle(self) -> None:
        run_cycle(self.todoist, self.calendar, self.store, self.config, clock=lambda: NOW)


def write_config(tmp_path: Path, body: str) -> Config:
    path = tmp_path / "config.yaml"
    path.write_text(body)
    return load_config(path)


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(write_config(tmp_path, "calendar_id: todoist@group.calendar.google.com\n"))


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
    world.todoist.add_task("t1", "Write report", due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=UTC))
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
    world = World(write_config(tmp_path, "calendar_id: cal\ndry_run: true\n"))
    world.todoist.add_task("t1", "Write report", due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=UTC))
    tasks_before = world.todoist.tasks()

    with caplog.at_level(logging.INFO):
        world.cycle()

    assert "insert event" in caplog.text
    assert "Write report" in caplog.text
    assert world.calendar.events() == []
    assert world.calendar.writes == []
    assert world.todoist.tasks() == tasks_before


def test_switching_from_dry_run_to_live_carries_out_the_same_plan(tmp_path: Path) -> None:
    world = World(write_config(tmp_path, "calendar_id: cal\ndry_run: true\n"))
    world.todoist.add_task("t1", "Write report", due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=UTC))
    world.cycle()
    world.cycle()

    world.config = replace(world.config, dry_run=False)
    world.cycle()

    [event] = world.calendar.events()
    assert event.todoist_id == "t1"


def test_cycle_that_fails_partway_is_retried_without_duplicate_events(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=UTC))
    world.todoist.add_task("t2", "Call Anna", due_datetime=datetime(2026, 10, 18, 11, 0, tzinfo=UTC))
    world.calendar.failing_inserts = {"t2"}
    with pytest.raises(CalendarUnavailable):
        world.cycle()

    world.calendar.failing_inserts = set()
    world.cycle()

    assert sorted(e.todoist_id or "" for e in world.calendar.events()) == ["t1", "t2"]


def test_expired_calendar_sync_token_falls_back_to_a_full_listing(world: World) -> None:
    world.todoist.add_task("t1", "Write report", due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=UTC))
    world.cycle()
    world.calendar.expire_sync_tokens()
    world.todoist.add_task("t2", "Call Anna", due_datetime=datetime(2026, 10, 18, 11, 0, tzinfo=UTC))

    world.cycle()
    world.calendar.writes.clear()
    world.cycle()

    assert sorted(e.todoist_id or "" for e in world.calendar.events()) == ["t1", "t2"]
    assert world.calendar.writes == []
