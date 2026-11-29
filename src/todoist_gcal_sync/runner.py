"""The long-running service: a sync cycle, a healthchecks.io ping (if
HEALTHCHECKS_PING_URL is set), a wait,
and again, until the process is stopped:

    uv run python -m todoist_gcal_sync.runner [--config config.yaml] [--env .env] [--state state.sqlite]
        [--key-file secrets/service-account.json]

The Docker image runs this with the state on a volume (see README.md).
"""

import argparse
import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import NoReturn, Protocol

from todoist_gcal_sync import __version__
from todoist_gcal_sync.config import (
    DEFAULT_ENV_FILE,
    DEFAULT_KEY_FILE,
    ConfigError,
    load_config,
    load_secrets,
)
from todoist_gcal_sync.domain import CycleRefused
from todoist_gcal_sync.engine import run_cycle
from todoist_gcal_sync.google_calendar import GoogleCalendarAdapter
from todoist_gcal_sync.healthchecks import HealthchecksPinger
from todoist_gcal_sync.logs import set_log_level, start_logging
from todoist_gcal_sync.state import StateStore
from todoist_gcal_sync.todoist_api import TodoistAdapter

# Not `__name__`, which is `__main__` when run with `-m`: the configured level
# is set on the package's loggers.
log = logging.getLogger("todoist_gcal_sync.runner")


class Pinger(Protocol):
    def ping(self) -> None:
        """Report a successful cycle to the uptime monitor."""
        ...


def run_forever(
    cycle: Callable[[], None],
    pinger: Pinger | None,
    interval_seconds: float,
    sleep: Callable[[float], None] = time.sleep,
) -> NoReturn:
    while True:
        try:
            cycle()
        except CycleRefused as refused:
            # Not a fault to debug: the message says what the operator has to do.
            log.error("cycle refused: %s", refused)
        except Exception:
            # No ping, so healthchecks.io alerts if failures persist. Each
            # cycle is safe to retry, so the next one simply tries again.
            log.exception("cycle failed")
        else:
            if pinger is not None:
                try:
                    pinger.ping()
                except Exception:
                    # The sync itself worked; a missed ping only risks a false alert.
                    log.warning("healthchecks.io ping failed", exc_info=True)
        sleep(interval_seconds)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run the Todoist ↔ Google Calendar sync until stopped."
    )
    parser.add_argument("--config", type=Path, default=Path("config.yaml"))
    parser.add_argument(
        "--env", type=Path, default=DEFAULT_ENV_FILE, help="secrets file; the environment wins"
    )
    parser.add_argument(
        "--state", type=Path, default=Path("state.sqlite"), help="SQLite state file"
    )
    parser.add_argument(
        "--key-file",
        type=Path,
        default=DEFAULT_KEY_FILE,
        metavar="PATH",
        help="Google service-account key",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)

    start_logging("%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        config = load_config(args.config)
        secrets = load_secrets(args.env)
    except ConfigError as error:
        # At the default level: the configured one isn't known.
        log.error("%s", error)
        raise SystemExit(1) from None
    set_log_level(config.log_level)

    pinger = (
        None
        if secrets.healthchecks_ping_url is None
        else HealthchecksPinger.from_url(secrets.healthchecks_ping_url)
    )
    # Logged before connecting to Google, so even a start that fails there shows what is running.
    log.info(
        "starting v%s: every %d min, %s, state in %s, %s",
        __version__,
        config.interval_minutes,
        "dry run" if config.dry_run else "live",
        args.state,
        "pinging healthchecks.io" if pinger else "no healthchecks.io ping",
    )

    todoist = TodoistAdapter.from_token(secrets.todoist_api_token)
    calendar = GoogleCalendarAdapter.from_service_account_file(args.key_file, secrets.calendar_id)
    store = StateStore.open(str(args.state))

    run_forever(
        lambda: run_cycle(todoist, calendar, store, config, clock=lambda: datetime.now(UTC)),
        pinger,
        interval_seconds=config.interval_minutes * 60,
    )


if __name__ == "__main__":
    main()
