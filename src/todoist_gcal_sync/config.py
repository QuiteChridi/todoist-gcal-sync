"""Loading and validating `config.yaml`."""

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
    dry_run: bool = False


def load_config(path: Path) -> Config:
    raw: Any = yaml.safe_load(path.read_text()) or {}
    if not isinstance(raw, dict):
        raise ConfigError(f"{path}: expected a mapping at the top level")
    data: dict[str, Any] = raw  # pyright: ignore[reportUnknownVariableType]

    unknown = set(data) - {"calendar_id", "default_duration_minutes", "dry_run"}
    if unknown:
        raise ConfigError(f"{path}: unknown keys: {', '.join(sorted(unknown))}")

    calendar_id = data.get("calendar_id")
    if not isinstance(calendar_id, str) or not calendar_id:
        raise ConfigError(f"{path}: calendar_id is required")

    duration = data.get("default_duration_minutes", 60)
    if not isinstance(duration, int) or isinstance(duration, bool) or duration <= 0:
        raise ConfigError(f"{path}: default_duration_minutes must be a positive integer")

    dry_run = data.get("dry_run", False)
    if not isinstance(dry_run, bool):
        raise ConfigError(f"{path}: dry_run must be true or false")

    return Config(calendar_id=calendar_id, default_duration_minutes=duration, dry_run=dry_run)
