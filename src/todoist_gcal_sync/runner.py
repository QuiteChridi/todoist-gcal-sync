"""The long-running service: a sync cycle, a healthchecks.io ping, a wait,
and again, until the process is stopped:

    uv run python -m todoist_gcal_sync.runner [--config config.yaml] [--env .env] [--state state.sqlite]

The Docker image runs this with the state on a volume (see README.md).
"""

import argparse
import logging
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import NoReturn, Protocol

from todoist_gcal_sync.config import ConfigError, load_config, load_secrets
from todoist_gcal_sync.engine import run_cycle
from todoist_gcal_sync.google_calendar import GoogleCalendarAdapter
from todoist_gcal_sync.healthchecks import HealthchecksPinger
from todoist_gcal_sync.state import StateStore
from todoist_gcal_sync.todoist_api import TodoistAdapter

log = logging.getLogger(__name__)


class Pinger(Protocol):
    def ping(self) -> None:
        """Report a successful cycle to the uptime monitor."""
        ...


def run_forever(
    cycle: Callable[[], None],
    pinger: Pinger,
    interval_seconds: float,
    sleep: Callable[[float], None] = time.sleep,
) -> NoReturn:
    while True:
        try:
            cycle()
        except Exception:
            # No ping, so healthchecks.io alerts if failures persist. Each
            # cycle is safe to retry, so the next one simply tries again.
            log.exception("cycle failed")
        else:
            try:
                pinger.ping()
            except Exception:
                # The sync itself worked; a missed ping only risks a false alert.
                log.warning("healthchecks.io ping failed", exc_info=True)
        sleep(interval_seconds)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Run the Todoist ↔ Google Calendar sync until stopped.")
    parser.add_argument("--config", type=Path, default=Path("config.yaml"))
    parser.add_argument("--env", type=Path, default=Path(".env"), help="secrets file; the environment wins")
    parser.add_argument("--state", type=Path, default=Path("state.sqlite"), help="SQLite state file")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, stream=sys.stdout, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    config = load_config(args.config)
    secrets = load_secrets(args.env)
    if secrets.healthchecks_ping_url is None:
        raise ConfigError(f"HEALTHCHECKS_PING_URL is not set in the environment or {args.env}")

    todoist = TodoistAdapter.from_token(secrets.todoist_api_token)
    calendar = GoogleCalendarAdapter.from_service_account_file(secrets.service_account_key_file, secrets.calendar_id)
    store = StateStore.open(str(args.state))
    log.info(
        "starting: every %d min, %s, state in %s",
        config.interval_minutes,
        "dry run" if config.dry_run else "live",
        args.state,
    )

    run_forever(
        lambda: run_cycle(todoist, calendar, store, config, clock=lambda: datetime.now(UTC)),
        HealthchecksPinger.from_url(secrets.healthchecks_ping_url),
        interval_seconds=config.interval_minutes * 60,
    )


if __name__ == "__main__":
    main()
