"""Run one dry-run cycle against the real Todoist account and calendar and
print the planned writes:

    uv run python -m todoist_gcal_sync.dry_run [--config config.yaml] [--env .env] [--key-file PATH]

Secrets come from the environment, or else from the `--env` file (default
`.env` in the working directory): `TODOIST_API_TOKEN` and
`GOOGLE_CALENDAR_ID`. The service-account key is read from `--key-file`
(default `secrets/service-account.json`).

Nothing is written to either side. Without `--state` the cycle starts from an
empty state store, so it plans what a first live cycle would do.
"""

import argparse
import logging
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from todoist_gcal_sync import __version__
from todoist_gcal_sync.config import (
    DEFAULT_ENV_FILE,
    DEFAULT_KEY_FILE,
    ConfigError,
    load_config,
    load_secrets,
)
from todoist_gcal_sync.engine import run_cycle
from todoist_gcal_sync.google_calendar import GoogleCalendarAdapter
from todoist_gcal_sync.logs import set_log_level, start_logging
from todoist_gcal_sync.state import StateStore
from todoist_gcal_sync.todoist_api import TodoistAdapter

# Not `__name__`, which is `__main__` when run with `-m`: the configured level
# is set on the package's loggers.
log = logging.getLogger("todoist_gcal_sync.dry_run")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--config", type=Path, default=Path("config.yaml"))
    parser.add_argument(
        "--env", type=Path, default=DEFAULT_ENV_FILE, help="secrets file; the environment wins"
    )
    parser.add_argument(
        "--state", default=":memory:", help="SQLite state file (default: empty, in memory)"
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

    start_logging("%(levelname)s %(name)s: %(message)s")
    log.info("dry run v%s", __version__)
    try:
        config = replace(load_config(args.config), dry_run=True)
        secrets = load_secrets(args.env)
    except ConfigError as error:
        # At the default level: the configured one isn't known.
        log.error("%s", error)
        raise SystemExit(1) from None
    set_log_level(config.log_level)

    run_cycle(
        TodoistAdapter.from_token(secrets.todoist_api_token),
        GoogleCalendarAdapter.from_service_account_file(args.key_file, secrets.calendar_id),
        StateStore.open(args.state),
        config,
        clock=lambda: datetime.now(UTC),
    )


if __name__ == "__main__":
    main()
