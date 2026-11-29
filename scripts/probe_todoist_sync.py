"""Record what Todoist reports after completing, deleting and undating tasks.

Run against a real account:

    uv run python scripts/probe_todoist_sync.py [--env .env]

`TODOIST_API_TOKEN` comes from the environment, or else from the `--env` file.
In a throwaway project, each task in `PROBES` gets one action, and what Todoist
reports is written to `tests/fixtures/todoist/`, sanitized to the probe tasks
and placeholder ids and tokens. The findings are printed, and the project is
deleted.
"""

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from todoist_gcal_sync.config import DEFAULT_ENV_FILE, read_env

API = "https://api.todoist.com/api/v1"
ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures" / "todoist"

PROBES = {
    "complete": {"content": "probe: complete me", "due": {"string": "tomorrow"}},
    "delete": {"content": "probe: delete me", "due": {"string": "tomorrow"}},
    "undate": {"content": "probe: remove my date", "due": {"string": "tomorrow"}},
    "recurring": {"content": "probe: recurring", "due": {"string": "every day"}},
}

USER_ID_KEYS = {
    "user_id",
    "added_by_uid",
    "assigned_by_uid",
    "responsible_uid",
    "completed_by_uid",
    "initiator_id",
    "owner_id",
    "creator_id",
}


def parse_args(
    argv: list[str] | None = None, description: str | None = __doc__
) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=description, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--env", type=Path, default=DEFAULT_ENV_FILE, help="secrets file; the environment wins"
    )
    return parser.parse_args(argv)


def load_token(env_file: Path, environ: Mapping[str, str] = os.environ) -> str:
    token = read_env(env_file, environ).get("TODOIST_API_TOKEN")
    if not token:
        sys.exit(f"TODOIST_API_TOKEN is not set in the environment or {env_file}")
    return token


class Todoist:
    def __init__(self, token: str) -> None:
        self.token = token

    def _request(self, method: str, path: str, params: dict[str, str]) -> Any:
        url = f"{API}{path}"
        data = None
        if method == "GET":
            url += "?" + urllib.parse.urlencode(params)
        else:
            data = urllib.parse.urlencode(params).encode()
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Authorization", f"Bearer {self.token}")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as e:
            sys.exit(f"{method} {path} failed: {e.code} {e.read().decode()[:500]}")

    def sync(self, sync_token: str) -> Any:
        return self._request(
            "POST", "/sync", {"sync_token": sync_token, "resource_types": '["items"]'}
        )

    def commands(self, commands: list[dict[str, Any]]) -> Any:
        for c in commands:
            c.setdefault("uuid", str(uuid.uuid4()))
        result = self._request("POST", "/sync", {"commands": json.dumps(commands)})
        for c in commands:
            status = result["sync_status"].get(c["uuid"])
            if status != "ok":
                raise RuntimeError(f"command {c['type']} failed: {status}")
        return result

    def completed(self, since: datetime, until: datetime) -> Any:
        return self._request(
            "GET",
            "/tasks/completed/by_completion_date",
            {"since": iso(since), "until": iso(until), "limit": "200"},
        )

    def activities(self) -> Any:
        return self._request("GET", "/activities", {"object_type": "item", "limit": "100"})


def iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


class Sanitizer:
    """Replaces real ids, user ids, sync tokens and cursors with stable placeholders."""

    def __init__(self, ids: dict[str, str]) -> None:
        self.ids = dict(ids)
        self.users: dict[str, str] = {}
        self.tokens: dict[str, str] = {}
        self.activities: dict[int, str] = {}

    def __call__(self, value: Any, key: str | None = None) -> Any:
        if isinstance(value, dict):
            return {k: self(v, k) for k, v in value.items()}  # type: ignore[union-attr]
        if isinstance(value, list):
            return [self(v) for v in value]  # type: ignore[union-attr]
        if value is None or isinstance(value, bool):
            return value
        if key in USER_ID_KEYS:
            return self.users.setdefault(str(value), f"user-{len(self.users) + 1}")
        if key == "sync_token":
            return self.tokens.setdefault(str(value), f"sync-token-{len(self.tokens) + 1}")
        if key == "id" and isinstance(value, int):  # activity event ids
            return self.activities.setdefault(value, f"activity-{len(self.activities) + 1}")
        if key == "next_cursor":
            return "cursor-1"
        if isinstance(value, str) and value in self.ids:
            return self.ids[value]
        return value


def keep_probe_items(payload: Any, probe_ids: set[str], key: str) -> Any:
    """Drop everything in `payload[key]` that isn't about a probe task."""
    out = dict(payload)
    out[key] = [
        x
        for x in payload.get(key, [])
        if x.get("id") in probe_ids
        or x.get("object_id") in probe_ids
        or x.get("task_id") in probe_ids
    ]
    return out


def find(items: list[dict[str, Any]], task_id: str) -> list[dict[str, Any]]:
    return [x for x in items if task_id in (x.get("id"), x.get("object_id"), x.get("task_id"))]


def main() -> None:
    api = Todoist(load_token(parse_args().env))
    started = datetime.now(UTC) - timedelta(minutes=1)
    raw: dict[str, Any] = {}

    token = api.sync("*")["sync_token"]  # full sync: only the token is kept

    commands: list[dict[str, Any]] = [
        {"type": "project_add", "temp_id": "probe-project", "args": {"name": "gcal-sync probe"}}
    ]
    for name, args in PROBES.items():
        commands.append(
            {
                "type": "item_add",
                "temp_id": f"task-{name}",
                "args": {**args, "project_id": "probe-project"},
            }
        )
    mapping = api.commands(commands)["temp_id_mapping"]
    project_id = mapping["probe-project"]
    task_ids = {name: mapping[f"task-{name}"] for name in PROBES}
    probe_ids = set(task_ids.values())

    try:
        r = api.sync(token)
        raw["sync_01_after_add"], token = r, r["sync_token"]

        actions: list[tuple[str, dict[str, Any]]] = [
            (
                "sync_02_after_complete",
                {"type": "item_close", "args": {"id": task_ids["complete"]}},
            ),
            ("sync_03_after_delete", {"type": "item_delete", "args": {"id": task_ids["delete"]}}),
            (
                "sync_04_after_remove_date",
                {"type": "item_update", "args": {"id": task_ids["undate"], "due": None}},
            ),
            (
                "sync_05_after_recurring_complete",
                {"type": "item_close", "args": {"id": task_ids["recurring"]}},
            ),
        ]
        for fixture, command in actions:
            api.commands([command])
            r = api.sync(token)
            raw[fixture], token = r, r["sync_token"]

        # Completion history and activity can lag a little behind /sync.
        for _ in range(10):
            raw["completed_by_completion_date"] = api.completed(
                started, datetime.now(UTC) + timedelta(minutes=1)
            )
            raw["activities"] = api.activities()
            seen = {a.get("object_id") for a in raw["activities"].get("results", [])}
            if probe_ids <= seen:
                break
            time.sleep(3)
    finally:
        try:
            api.commands([{"type": "project_delete", "args": {"id": project_id}}])
        except Exception as e:  # noqa: BLE001 - report and keep the findings
            print(f"WARNING: could not delete probe project {project_id}: {e}", file=sys.stderr)

    ids = {project_id: "project-probe"} | {v: f"task-{k}" for k, v in task_ids.items()}
    sanitize = Sanitizer(ids)
    FIXTURES.mkdir(parents=True, exist_ok=True)
    clean: dict[str, Any] = {}
    for name, payload in raw.items():
        key = "results" if name == "activities" else "items"
        payload = keep_probe_items(payload, probe_ids, key)
        if name.startswith("sync_"):
            payload["temp_id_mapping"] = {}
        clean[name] = sanitize(payload)
        (FIXTURES / f"{name}.json").write_text(json.dumps(clean[name], indent=2) + "\n")

    print_summary(clean)


def print_summary(clean: dict[str, Any]) -> None:
    def item_line(fixture: str, task: str) -> str:
        found = find(clean[fixture]["items"], f"task-{task}")
        if not found:
            return f"- `{fixture}`: task-{task} **not reported**"
        x = found[0]
        due = x.get("due")
        due_s = (
            "none" if due is None else f"{due.get('date')} (recurring={due.get('is_recurring')})"
        )
        return (
            f"- `{fixture}`: task-{task} reported; checked={x.get('checked')}, "
            f"is_deleted={x.get('is_deleted')}, completed_at={x.get('completed_at')}, due={due_s}"
        )

    print("## Findings (generated by scripts/probe_todoist_sync.py)\n")
    print("### Incremental /sync")
    print(item_line("sync_01_after_add", "recurring"))
    print(item_line("sync_02_after_complete", "complete"))
    print(item_line("sync_03_after_delete", "delete"))
    print(item_line("sync_04_after_remove_date", "undate"))
    print(item_line("sync_05_after_recurring_complete", "recurring"))
    print("\n### /tasks/completed/by_completion_date")
    for task in PROBES:
        found = find(clean["completed_by_completion_date"]["items"], f"task-{task}")
        print(
            f"- task-{task}: {len(found)} entr{'y' if len(found) == 1 else 'ies'}"
            + (f"; checked={found[0].get('checked')}, due={found[0].get('due')}" if found else "")
        )
    print("\n### /activities")
    for task in PROBES:
        events = [a.get("event_type") for a in find(clean["activities"]["results"], f"task-{task}")]
        print(f"- task-{task}: {events}")
    print(f"\nFixtures written to {FIXTURES.relative_to(ROOT)}/")


if __name__ == "__main__":
    main()
