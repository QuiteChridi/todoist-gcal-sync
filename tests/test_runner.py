import logging
import tomllib
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from todoist_gcal_sync.domain import CycleRefused
from todoist_gcal_sync.runner import Pinger, main, parse_args, run_forever


class StopLoop(Exception):
    """Raised by the fake sleep to end the otherwise endless loop."""


class FakePinger:
    def __init__(self) -> None:
        self.pings = 0

    def ping(self) -> None:
        self.pings += 1


class FakeSleep:
    """Records each wait and stops the loop after `cycles` cycles."""

    def __init__(self, cycles: int) -> None:
        self.cycles = cycles
        self.waits: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.waits.append(seconds)
        if len(self.waits) >= self.cycles:
            raise StopLoop


def run(
    cycle: Callable[[], None], pinger: Pinger | None, cycles: int, interval_seconds: float = 120
) -> FakeSleep:
    sleep = FakeSleep(cycles)
    with pytest.raises(StopLoop):
        run_forever(cycle, pinger, interval_seconds=interval_seconds, sleep=sleep)
    return sleep


def test_each_successful_cycle_pings_and_waits_the_interval() -> None:
    cycles_run: list[int] = []
    pinger = FakePinger()

    sleep = run(lambda: cycles_run.append(1), pinger, cycles=3)

    assert len(cycles_run) == 3
    assert pinger.pings == 3
    assert sleep.waits == [120, 120, 120]


def test_failed_cycle_logs_the_error_skips_the_ping_and_the_next_cycle_still_runs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    outcomes = iter([None, RuntimeError("Todoist is down"), None])
    pinger = FakePinger()

    def cycle() -> None:
        if (error := next(outcomes)) is not None:
            raise error

    with caplog.at_level(logging.ERROR):
        sleep = run(cycle, pinger, cycles=3)

    assert pinger.pings == 2
    assert sleep.waits == [120, 120, 120]
    [record] = caplog.records
    assert "cycle failed" in record.getMessage()
    assert record.exc_info is not None and "Todoist is down" in str(record.exc_info[1])


def test_refused_cycle_logs_only_its_reason_and_skips_the_ping(
    caplog: pytest.LogCaptureFixture,
) -> None:
    pinger = FakePinger()

    def cycle() -> None:
        raise CycleRefused("Refusing to sync: see README › Starting over")

    with caplog.at_level(logging.ERROR):
        run(cycle, pinger, cycles=2)

    assert pinger.pings == 0
    assert [r.getMessage() for r in caplog.records] == [
        "cycle refused: Refusing to sync: see README › Starting over"
    ] * 2
    assert all(r.exc_info is None for r in caplog.records)


class UnreachablePinger:
    def ping(self) -> None:
        raise ConnectionError("hc-ping.com unreachable")


def test_failed_ping_is_logged_and_the_loop_keeps_going(caplog: pytest.LogCaptureFixture) -> None:
    cycles_run: list[int] = []

    with caplog.at_level(logging.WARNING):
        run(lambda: cycles_run.append(1), UnreachablePinger(), cycles=2)

    assert len(cycles_run) == 2
    assert [r.getMessage() for r in caplog.records] == ["healthchecks.io ping failed"] * 2


def test_without_a_pinger_cycles_still_run_and_nothing_is_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    cycles_run: list[int] = []

    with caplog.at_level(logging.WARNING):
        sleep = run(lambda: cycles_run.append(1), None, cycles=2)

    assert len(cycles_run) == 2
    assert sleep.waits == [120, 120]
    assert caplog.records == []


def test_key_file_defaults_to_the_secrets_folder() -> None:
    assert parse_args([]).key_file == Path("secrets/service-account.json")


def test_key_file_option_overrides_the_default() -> None:
    args = parse_args(["--key-file", "/run/secrets/google-service-account.json"])

    assert args.key_file == Path("/run/secrets/google-service-account.json")


@pytest.fixture(autouse=True)
def restore_log_levels() -> Iterator[None]:
    """`main` sets the levels of the root and the package logger for the
    whole process; other tests expect them as they were."""
    root, package = logging.getLogger(), logging.getLogger("todoist_gcal_sync")
    levels = root.level, package.level
    yield
    root.setLevel(levels[0])
    package.setLevel(levels[1])


def start_runner(tmp_path: Path, config_body: str) -> None:
    """Run `main` until it stops at the missing key file, right after
    startup and before the endless loop."""
    config = tmp_path / "config.yaml"
    config.write_text(config_body)
    env = tmp_path / ".env"
    env.write_text("TODOIST_API_TOKEN=token\nGOOGLE_CALENDAR_ID=cal@group.calendar.google.com\n")
    with pytest.raises(FileNotFoundError):
        main(
            [
                "--config",
                str(config),
                "--env",
                str(env),
                "--state",
                ":memory:",
                "--key-file",
                str(tmp_path / "missing.json"),
            ]
        )


def test_startup_log_names_the_release_version_before_connecting_to_google(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    pyproject = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text())

    with caplog.at_level(logging.INFO):
        start_runner(tmp_path, "interval_minutes: 1\n")

    assert f"starting v{pyproject['project']['version']}: every 1 min, live" in caplog.text


def test_at_log_level_warning_info_lines_are_left_out(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        start_runner(tmp_path, "log_level: warning\n")

    assert "starting v" not in caplog.text


def test_log_level_debug_reaches_the_sync_but_not_the_libraries(tmp_path: Path) -> None:
    start_runner(tmp_path, "log_level: debug\n")

    assert logging.getLogger("todoist_gcal_sync.engine").isEnabledFor(logging.DEBUG)
    for library in ("urllib3", "google.auth", "googleapiclient"):
        assert not logging.getLogger(library).isEnabledFor(logging.INFO)
        assert logging.getLogger(library).isEnabledFor(logging.WARNING)


def test_a_config_error_is_logged_at_the_default_level_and_stops_the_runner(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    config = tmp_path / "config.yaml"
    config.write_text("log_level: verbose\n")

    with caplog.at_level(logging.INFO), pytest.raises(SystemExit) as stopped:
        main(["--config", str(config), "--env", str(tmp_path / ".env")])

    assert stopped.value.code == 1
    assert "log_level must be debug, info, warning or error" in caplog.text
