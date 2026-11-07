"""Record whether rescheduling a recurring task keeps its recurrence.

Ticket 02. Run against a real account:

    uv run python scripts/probe_recurring_reschedule.py

It reads `TODOIST_API_TOKEN` from `~/.config/todoist-gcal-sync/.env` and creates a
throwaway project with one recurring task per variant. Each task is rescheduled
with `item_update` the way the sync will when its event is moved in the
calendar: either the new date alone, or the new date plus the original
recurrence `string` and `lang` (and one extra variant with `is_recurring`). It
covers both date-only and datetime dues, and switching between them (an event
dragged between all-day and timed), sending either the original string or one
rewritten to match. The task's `due` is recorded after the update, after closing
the task once to see what the next occurrence becomes, and once more a few
seconds later to catch stale reads. It prints a findings summary and deletes the
project.
"""

import json
import sys
import time
from datetime import date, timedelta
from typing import Any

from probe_todoist_sync import Todoist, load_token

# Date-only and datetime recurring tasks, both "every day" so the next
# occurrence shows whether the recurrence follows the new date and time.
ORIGINAL = {
    "date": {"string": "every day", "lang": "en"},
    "datetime": {"string": "every day at 10:00", "lang": "en"},
}


def new_due_date(kind: str) -> str:
    """The date the event is "moved" to: 3 days out, and to 14:30 for timed tasks."""
    moved = (date.today() + timedelta(days=3)).isoformat()
    return moved if kind == "date" else f"{moved}T14:30:00"


# (variant name, original kind, kind moved to, extra due fields sent next to the new date)
VARIANTS: list[tuple[str, str, str, dict[str, Any]]] = [
    ("date only", "date", "date", {}),
    ("date + string/lang", "date", "date", {"string": "every day", "lang": "en"}),
    ("date + is_recurring", "date", "date", {"is_recurring": True}),
    ("datetime only", "datetime", "datetime", {}),
    (
        "datetime + string/lang",
        "datetime",
        "datetime",
        {"string": "every day at 10:00", "lang": "en"},
    ),
    ("datetime + is_recurring", "datetime", "datetime", {"is_recurring": True}),
    (
        "all-day -> timed, original string",
        "date",
        "datetime",
        {"string": "every day", "lang": "en"},
    ),
    (
        "all-day -> timed, string with new time",
        "date",
        "datetime",
        {"string": "every day at 14:30", "lang": "en"},
    ),
    (
        "timed -> all-day, original string",
        "datetime",
        "date",
        {"string": "every day at 10:00", "lang": "en"},
    ),
    (
        "timed -> all-day, string without time",
        "datetime",
        "date",
        {"string": "every day", "lang": "en"},
    ),
]


def get_task(api: Todoist, task_id: str) -> Any:
    return api._request("GET", f"/tasks/{task_id}", {})  # pyright: ignore[reportPrivateUsage]


def show(due: Any) -> str:
    if due is None:
        return "`null`"
    keys = ("date", "string", "is_recurring", "timezone", "lang")
    return "`" + json.dumps({k: due.get(k) for k in keys}) + "`"


def main() -> None:
    api = Todoist(load_token())

    commands: list[dict[str, Any]] = [
        {
            "type": "project_add",
            "temp_id": "probe-project",
            "args": {"name": "gcal-sync reschedule probe"},
        }
    ]
    for i, (name, kind, _, _) in enumerate(VARIANTS):
        commands.append(
            {
                "type": "item_add",
                "temp_id": f"task-{i}",
                "args": {
                    "content": f"probe: {name}",
                    "due": ORIGINAL[kind],
                    "project_id": "probe-project",
                },
            }
        )
    mapping = api.commands(commands)["temp_id_mapping"]
    project_id = mapping["probe-project"]
    task_ids = [mapping[f"task-{i}"] for i in range(len(VARIANTS))]

    rows: list[dict[str, Any]] = []
    try:
        for task_id, (name, _, moved_kind, extra) in zip(task_ids, VARIANTS, strict=True):
            sent = {"date": new_due_date(moved_kind), **extra}
            before = get_task(api, task_id)["due"]
            try:
                api.commands([{"type": "item_update", "args": {"id": task_id, "due": sent}}])
            except RuntimeError as e:  # a rejected shape is a finding too
                rows.append({"variant": name, "sent": sent, "before": before, "error": str(e)})
                continue
            after_update = get_task(api, task_id)["due"]
            api.commands([{"type": "item_close", "args": {"id": task_id}}])
            after_close = get_task(api, task_id)
            rows.append(
                {
                    "variant": name,
                    "sent": sent,
                    "before": before,
                    "after_update": after_update,
                    "after_close": after_close["due"],
                    "checked_after_close": after_close.get("checked"),
                    "task_id": task_id,
                }
            )
        time.sleep(5)
        for r in rows:
            if "task_id" in r:
                reread = get_task(api, r["task_id"])
                r["reread"], r["checked_reread"] = reread["due"], reread.get("checked")
    finally:
        try:
            api.commands([{"type": "project_delete", "args": {"id": project_id}}])
        except Exception as e:  # noqa: BLE001 - report and keep the findings
            print(f"WARNING: could not delete probe project {project_id}: {e}", file=sys.stderr)

    print_summary(rows)


def print_summary(rows: list[dict[str, Any]]) -> None:
    print("## Findings (generated by scripts/probe_recurring_reschedule.py)\n")
    print(
        f"Run on {date.today().isoformat()}; tasks were moved to {new_due_date('date')} "
        "(14:30 when moved to a time).\n"
    )
    for r in rows:
        if "error" in r:
            print(f"### {r['variant']}: update rejected")
            print(f"- sent `due`: `{json.dumps(r['sent'])}`")
            print(f"- before: {show(r['before'])}")
            print(f"- error: {r['error']}\n")
            continue
        kept = (r["after_update"] or {}).get("is_recurring")
        print(f"### {r['variant']}: is_recurring after update = {kept}")
        print(f"- sent `due`: `{json.dumps(r['sent'])}`")
        print(f"- before: {show(r['before'])}")
        print(f"- after update: {show(r['after_update'])}")
        print(f"- after close: {show(r['after_close'])} (checked={r['checked_after_close']})")
        if (r["reread"], r["checked_reread"]) != (r["after_close"], r["checked_after_close"]):
            print(f"- re-read 5s later: {show(r['reread'])} (checked={r['checked_reread']})")
        else:
            print("- re-read 5s later: unchanged")
        print()


if __name__ == "__main__":
    main()
