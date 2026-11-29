"""Loading and validating `config.yaml` (how the sync behaves) and `.env`
(the secrets, and which accounts and calendar to sync)."""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, get_args

import yaml


class ConfigError(ValueError):
    pass


EVENT_COLORS = {
    "lavender": "1",
    "sage": "2",
    "grape": "3",
    "flamingo": "4",
    "banana": "5",
    "tangerine": "6",
    "peacock": "7",
    "graphite": "8",
    "blueberry": "9",
    "basil": "10",
    "tomato": "11",
}
"""Google Calendar's event colors by name, with their color ids."""

type EventReminders = Literal["none", "default"]
"""Whether open events have no reminders, or the calendar's default ones."""

type LogLevel = Literal["debug", "info", "warning", "error"]
"""The least severe log lines the sync writes."""


@dataclass(frozen=True)
class Config:
    default_duration_minutes: int = 60
    interval_minutes: int = 2
    dry_run: bool = False
    exclude_projects: tuple[str, ...] = ()
    """Names of projects whose tasks are not synced, with their sub-projects."""
    history_window_days: int = 30
    """How long completed tasks stay synced. At most 90, the longest period
    Todoist's completed-tasks endpoint answers for."""
    exclude_label: str = "nocal"
    """Tasks with this label (without the `@`) are not synced."""
    completed_color: str = EVENT_COLORS["basil"]
    """The completed color, as a Google color id."""
    completed_prefix: str = "✓"
    """The completed prefix, without the space before the title; empty for none."""
    new_task_project: str = "Inbox"
    """The name of the new-task project; `Inbox`, in any case, is the
    account's Inbox."""
    create_tasks_from_events: bool = True
    """Whether an event the user creates in the calendar becomes a task."""
    event_reminders: EventReminders = "none"
    """Whether open live events have the calendar's default reminders."""
    log_level: LogLevel = "info"
    """The least severe lines the sync logs; libraries log warnings and
    errors only."""


def load_config(path: Path) -> Config:
    raw: Any = yaml.safe_load(path.read_text()) or {}
    if not isinstance(raw, dict):
        raise ConfigError(f"{path}: expected a mapping at the top level")
    data: dict[str, Any] = raw  # pyright: ignore[reportUnknownVariableType]

    if "calendar_id" in data:
        raise ConfigError(f"{path}: calendar_id has moved to .env as GOOGLE_CALENDAR_ID")
    unknown = set(data) - {
        "default_duration_minutes",
        "interval_minutes",
        "dry_run",
        "exclude_projects",
        "exclude_label",
        "history_window_days",
        "completed_color",
        "completed_prefix",
        "new_task_project",
        "create_tasks_from_events",
        "event_reminders",
        "log_level",
    }
    if unknown:
        raise ConfigError(f"{path}: unknown keys: {', '.join(sorted(unknown))}")

    def positive_int(key: str, default: int) -> int:
        value = data.get(key, default)
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            raise ConfigError(f"{path}: {key} must be a positive integer")
        return value

    duration = positive_int("default_duration_minutes", 60)
    interval = positive_int("interval_minutes", 2)
    history_window = positive_int("history_window_days", 30)
    if history_window > 90:
        raise ConfigError(f"{path}: history_window_days must be at most 90")

    def boolean(key: str, default: bool) -> bool:
        value = data.get(key, default)
        if not isinstance(value, bool):
            raise ConfigError(f"{path}: {key} must be true or false")
        return value

    dry_run = boolean("dry_run", False)
    create_tasks = boolean("create_tasks_from_events", True)

    exclude_projects = data.get("exclude_projects", [])
    if not isinstance(exclude_projects, list) or not all(
        isinstance(name, str) and name
        for name in exclude_projects  # pyright: ignore[reportUnknownVariableType]
    ):
        raise ConfigError(f"{path}: exclude_projects must be a list of project names")
    names = tuple(str(name) for name in exclude_projects)  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
    if any(name.casefold() == "inbox" for name in names):
        raise ConfigError(f"{path}: Inbox can't be excluded; give tasks the exclude label instead")

    label = data.get("exclude_label", "nocal")
    if isinstance(label, str):
        label = label.strip().removeprefix("@")
    if not isinstance(label, str) or not label or " " in label:
        raise ConfigError(f"{path}: exclude_label must be a label name")

    color = data.get("completed_color", "basil")
    if not isinstance(color, str) or color.casefold() not in EVENT_COLORS:
        raise ConfigError(f"{path}: completed_color must be one of {', '.join(EVENT_COLORS)}")

    prefix = data.get("completed_prefix", "✓")
    if not isinstance(prefix, str):
        raise ConfigError(f'{path}: completed_prefix must be a string; use "" for none')

    new_task_project = data.get("new_task_project", "Inbox")
    if not isinstance(new_task_project, str) or not new_task_project:
        raise ConfigError(f"{path}: new_task_project must be a project name")

    reminders = data.get("event_reminders", "none")
    if reminders not in get_args(EventReminders.__value__):
        raise ConfigError(f"{path}: event_reminders must be none or default")

    log_level = data.get("log_level", "info")
    if log_level not in get_args(LogLevel.__value__):
        raise ConfigError(f"{path}: log_level must be debug, info, warning or error")

    return Config(
        default_duration_minutes=duration,
        interval_minutes=interval,
        dry_run=dry_run,
        history_window_days=history_window,
        exclude_projects=names,
        exclude_label=label,
        completed_color=EVENT_COLORS[color.casefold()],
        completed_prefix=prefix.strip(),
        new_task_project=new_task_project,
        create_tasks_from_events=create_tasks,
        event_reminders=reminders,
        log_level=log_level,
    )


DEFAULT_KEY_FILE = Path("secrets/service-account.json")
"""Where the entry points look for the Google service-account key unless
`--key-file` says otherwise; the file itself is never committed."""


@dataclass(frozen=True)
class Secrets:
    """What `.env` holds: the secrets, and which accounts and calendar to sync."""

    todoist_api_token: str
    calendar_id: str
    """The "Todoist" calendar, shared with the service account."""
    healthchecks_ping_url: str | None = None
    """Pinged after each successful cycle; only the service needs it."""


DEFAULT_ENV_FILE = Path(".env")
"""Where every entry point looks for the secrets unless `--env` says
otherwise: `.env` in the working directory."""


def read_env(env_file: Path, environ: Mapping[str, str] = os.environ) -> dict[str, str]:
    """The variables of `env_file`, if it exists, overridden by the
    environment's.

    The environment wins so that Docker Compose's `env_file` and a local
    `.env` behave the same.
    """
    values = _read_env_file(env_file) if env_file.exists() else {}
    values.update(environ)
    return values


def load_secrets(env_file: Path, environ: Mapping[str, str] = os.environ) -> Secrets:
    """Read the secrets from the environment, falling back to `env_file`."""
    values = read_env(env_file, environ)

    def required(key: str) -> str:
        value = values.get(key, "")
        if not value:
            raise ConfigError(f"{key} is not set in the environment or {env_file}")
        return value

    return Secrets(
        todoist_api_token=required("TODOIST_API_TOKEN"),
        calendar_id=required("GOOGLE_CALENDAR_ID"),
        healthchecks_ping_url=values.get("HEALTHCHECKS_PING_URL") or None,
    )


def _read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.removeprefix("export ").partition("=")
        if not sep:
            raise ConfigError(f"{path}: expected KEY=VALUE, got {line!r}")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        values[key.strip()] = value
    return values
