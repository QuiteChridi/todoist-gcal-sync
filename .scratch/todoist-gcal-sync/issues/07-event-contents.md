# 07: Event contents

**What to build:** Events carry useful, generated content. The description is built from the task's Todoist description, project, labels, parent task (if any), and the link `https://app.todoist.com/app/task/{id}`. A dated subtask's event is titled with just the subtask's title, and its parent appears in the description. Events have no notifications (the default reminders are overridden with an empty list). Edits to an event's description in the calendar are overwritten on the next sync and never read back.

**Blocked by:** 06b

**Status:** done

**First step, a refactor with no change in behavior:** give one module ownership of what a task's event looks like. Today adding one event field means touching six places:
- the `Event` fields (`domain.py`)
- `_event_for`, which builds the event (`engine.py`)
- `_differs`, which compares it and hand-lists summary, start and end (`engine.py`)
- the snapshot encoder and `_event_from_json`, which guesses date or datetime by looking for `"T"` (`state.py`)
- `_resource` and `_event` in the Google adapter
- the fake calendar

Missing one place makes every cycle patch again, or misses an update, with no error. Tickets 07, 09 and 10 add description, reminders, colour, the ✓ prefix and the history-copy mark. After this step, one module builds an event's synced content from a task, decides whether a stored event needs a patch, and saves and reads that content back through the snapshot. Each of those fields is then added in one place. 06a's task snapshot decoder gets the same treatment, so neither decoder guesses date or datetime from the text. The existing tests pass unchanged. A direct test of the snapshot round trip is fine here, because the snapshot is this module's own seam.

- [x] First step: one module owns an event's synced content: built from a task, compared, and saved and read back through the snapshot
- [x] First step: no date-or-datetime guessing when snapshots are read back
- [x] Description contains the description, project, labels, parent (when present) and task link
- [x] Subtask event title is the plain subtask title
- [x] Events are written with reminders overridden to none
- [x] A calendar-side description edit doesn't change the task and is overwritten on the next cycle
- [x] Changing the task's project, labels or parent updates the description

## Comments

**2026-10-22 (agent):** Implemented.
- First step: `event_content.py` builds the event from a task (`event_for`) and decides whether a stored event needs a patch (`needs_patch`). It compares every `Event` field except the calendar-assigned `id`, `etag` and `updated`, so a new field needs no compare code. Snapshots moved to `snapshot.py`, a generic codec used for both task and event snapshots. That's a small departure from "one module": every field is saved, dates are tagged `{"date": …}` / `{"datetime": …}`, and tuples come back as tuples, so a new field needs no snapshot code and nothing guesses date or datetime. A new event field now needs three edits: the `Event` field, its value in `event_for`, and the calendar adapter's translation. The store migrates snapshots in the old untagged format once (`PRAGMA user_version` 1). Direct round-trip and migration tests are in `tests/test_state_store.py`.
- Description format: the task description, a blank line, then `Project: …`, `Labels: @a, @b`, `Parent: …` (lines left out when absent), then the task link. Project names come from a full projects read in each cycle where a task changed. Parent titles come from the cycle's changes, otherwise from `GET /api/v1/tasks/{id}` (new port methods `projects` and `task_titles`).
- Reminders: `Event.default_reminders`. The sync writes `{"useDefault": false, "overrides": []}`.
- The description and reminders are the "generated" fields. A calendar edit to them is overwritten on the next cycle: compared against the snapshot, so Google's own rewording can't cause a patch loop. When the task is unchanged, this happens only if nothing else about the event was edited. Other edits are left alone for ticket 11's Calendar → Todoist rules, so the overwrite doesn't revert a move.
- Known gaps:
  - Events synced before this ticket get their description and no-reminders only when their task next changes. Ticket 08's fingerprint full read should cover this rule upgrade too.
  - Renaming a project or a parent task leaves the old name in its children's descriptions until each child changes.
