"""The JSON form of task and event snapshots in the state store.

Every field of the snapshot is saved, so a field added to `Task` or `Event`
needs nothing here. Dates and datetimes are tagged (`{"date": ...}`,
`{"datetime": ...}`), so reading back never guesses which one a string is.
Tuples are saved as lists and come back as tuples. A field missing from an
older snapshot takes its default.
"""

import json
from dataclasses import fields
from datetime import date, datetime
from typing import Any

from todoist_gcal_sync.domain import Event, Task


def dumps(snapshot: Task | Event) -> str:
    """The snapshot as JSON text for the state store."""
    return json.dumps({f.name: _encode(getattr(snapshot, f.name)) for f in fields(snapshot)}, sort_keys=True)


def task_from(text: str) -> Task:
    """Read back a task snapshot saved by `dumps`."""
    return Task(**_fields(text))


def event_from(text: str) -> Event:
    """Read back an event snapshot saved by `dumps`."""
    return Event(**_fields(text))


def _fields(text: str) -> dict[str, Any]:
    return {name: _decode(value) for name, value in json.loads(text).items()}


def _encode(value: Any) -> Any:
    if isinstance(value, datetime):
        return {"datetime": value.isoformat()}
    if isinstance(value, date):
        return {"date": value.isoformat()}
    if isinstance(value, tuple):
        return [_encode(item) for item in value]  # pyright: ignore[reportUnknownVariableType]
    if value is None or isinstance(value, str | int | bool):
        return value
    raise TypeError(f"cannot store {type(value).__name__} in a snapshot")


def _decode(value: Any) -> Any:
    match value:
        case {"datetime": str(text)}:
            return datetime.fromisoformat(text)
        case {"date": str(text)}:
            return date.fromisoformat(text)
        case list():
            return tuple(_decode(item) for item in value)  # pyright: ignore[reportUnknownVariableType]
        case _:
            return value
