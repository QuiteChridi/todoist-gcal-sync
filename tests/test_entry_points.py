from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

import probe_recurring_reschedule
import probe_todoist_sync
from todoist_gcal_sync import dry_run, runner


@pytest.mark.parametrize(
    "parse_args",
    [
        runner.parse_args,
        dry_run.parse_args,
        probe_todoist_sync.parse_args,
        probe_recurring_reschedule.parse_args,
    ],
)
def test_every_entry_point_reads_secrets_from_dot_env_in_the_working_directory(
    parse_args: Callable[[list[str]], Any],
) -> None:
    assert parse_args([]).env == Path(".env")
    assert parse_args(["--env", "/elsewhere/.env"]).env == Path("/elsewhere/.env")


def test_probes_take_the_token_from_the_environment_before_the_env_file(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text("TODOIST_API_TOKEN=from-file\n")

    assert probe_todoist_sync.load_token(env, environ={}) == "from-file"
    assert probe_todoist_sync.load_token(env, environ={"TODOIST_API_TOKEN": "env"}) == "env"
