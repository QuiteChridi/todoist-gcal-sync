"""Logging for the entry points: to stdout, at the configured level for the
sync's own lines, and at WARNING for the libraries it uses."""

import logging
import sys

from todoist_gcal_sync.config import LogLevel

_SYNC = logging.getLogger("todoist_gcal_sync")
"""The parent of every logger of the sync, the entry points' included."""


def start_logging(format: str) -> None:
    """Log at the default level, INFO, until `set_log_level` is given the
    configured one. Libraries log at WARNING, whatever the level: their
    DEBUG lines carry request details, and can carry secrets."""
    logging.basicConfig(stream=sys.stdout, format=format)
    logging.getLogger().setLevel(logging.WARNING)
    _SYNC.setLevel(logging.INFO)


def set_log_level(level: LogLevel) -> None:
    """Log the sync's own lines from `level` up."""
    _SYNC.setLevel(level.upper())
