"""Loading and validating `config.yaml` and the secrets from `.env`."""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Config:
    calendar_id: str
    default_duration_minutes: int = 60
    interval_minutes: int = 2
    dry_run: bool = False


def load_config(path: Path) -> Config:
    raw: Any = yaml.safe_load(path.read_text()) or {}
    if not isinstance(raw, dict):
        raise ConfigError(f"{path}: expected a mapping at the top level")
    data: dict[str, Any] = raw  # pyright: ignore[reportUnknownVariableType]

    unknown = set(data) - {"calendar_id", "default_duration_minutes", "interval_minutes", "dry_run"}
    if unknown:
        raise ConfigError(f"{path}: unknown keys: {', '.join(sorted(unknown))}")

    calendar_id = data.get("calendar_id")
    if not isinstance(calendar_id, str) or not calendar_id:
        raise ConfigError(f"{path}: calendar_id is required")

    def positive_int(key: str, default: int) -> int:
        value = data.get(key, default)
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            raise ConfigError(f"{path}: {key} must be a positive integer")
        return value

    duration = positive_int("default_duration_minutes", 60)
    interval = positive_int("interval_minutes", 2)

    dry_run = data.get("dry_run", False)
    if not isinstance(dry_run, bool):
        raise ConfigError(f"{path}: dry_run must be true or false")

    return Config(
        calendar_id=calendar_id,
        default_duration_minutes=duration,
        interval_minutes=interval,
        dry_run=dry_run,
    )


@dataclass(frozen=True)
class Secrets:
    todoist_api_token: str
    service_account_key_file: Path
    """The Google service-account key; the file itself is never committed."""
    healthchecks_ping_url: str | None = None
    """Pinged after each successful cycle; only the service needs it."""


def load_secrets(env_file: Path, environ: Mapping[str, str] = os.environ) -> Secrets:
    """Read the secrets from the environment, falling back to `env_file`.

    The environment wins so that Docker Compose's `env_file` and a local
    `.env` behave the same.
    """
    values = _read_env_file(env_file) if env_file.exists() else {}
    values.update(environ)

    def required(key: str) -> str:
        value = values.get(key, "")
        if not value:
            raise ConfigError(f"{key} is not set in the environment or {env_file}")
        return value

    return Secrets(
        todoist_api_token=required("TODOIST_API_TOKEN"),
        service_account_key_file=Path(required("GOOGLE_SERVICE_ACCOUNT_KEY_FILE")),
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
