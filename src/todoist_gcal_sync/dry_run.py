"""Run one dry-run cycle against the real Todoist account and calendar and
print the planned writes:

    uv run python -m todoist_gcal_sync.dry_run [--config config.yaml] [--env PATH] [--key-file PATH]

Secrets come from the environment, or else from the `--env` file (default
`~/.config/todoist-gcal-sync/.env`): `TODOIST_API_TOKEN` and
`GOOGLE_CALENDAR_ID`. The service-account key is read from `--key-file`
(default `secrets/service-account.json`).

Nothing is written to either side. Without `--state` the cycle starts from an
empty state store, so it plans what a first live cycle would do.
"""

import argparse
import logging
import sys
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from todoist_gcal_sync import __version__
from todoist_gcal_sync.config import DEFAULT_KEY_FILE, load_config, load_secrets
from todoist_gcal_sync.engine import run_cycle
from todoist_gcal_sync.google_calendar import GoogleCalendarAdapter
from todoist_gcal_sync.state import StateStore
from todoist_gcal_sync.todoist_api import TodoistAdapter

log = logging.getLogger(__name__)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--config", type=Path, default=Path("config.yaml"))
    parser.add_argument("--env", type=Path, default=Path.home() / ".config/todoist-gcal-sync/.env")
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
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO, stream=sys.stdout, format="%(levelname)s %(name)s: %(message)s"
    )
    log.info("dry run v%s", __version__)
    config = replace(load_config(args.config), dry_run=True)
    secrets = load_secrets(args.env)

    run_cycle(
        TodoistAdapter.from_token(secrets.todoist_api_token),
        GoogleCalendarAdapter.from_service_account_file(args.key_file, secrets.calendar_id),
        StateStore.open(args.state),
        config,
        clock=lambda: datetime.now(UTC),
    )


if __name__ == "__main__":
    main()
