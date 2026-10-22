# 07: Event contents

**What to build:** Events carry useful, generated content. The description is built from the task's Todoist description, project, labels, parent task (if any), and the link `https://app.todoist.com/app/task/{id}`. A dated subtask's event is titled with just the subtask's title, and its parent appears in the description. Events have no notifications (the default reminders are overridden with an empty list). Edits to an event's description in the calendar are overwritten on the next sync and never read back.

**Blocked by:** 06b

**Status:** ready-for-agent

**First step, a refactor with no change in behavior:** give one module ownership of what a task's event looks like. Today adding one event field means touching six places:
- the `Event` fields (`domain.py`)
- `_event_for`, which builds the event (`engine.py`)
- `_differs`, which compares it and hand-lists summary, start and end (`engine.py`)
- the snapshot encoder and `_event_from_json`, which guesses date or datetime by looking for `"T"` (`state.py`)
- `_resource` and `_event` in the Google adapter
- the fake calendar

Missing one place makes every cycle patch again, or misses an update, with no error. Tickets 07, 09 and 10 add description, reminders, colour, the ✓ prefix and the history-copy mark. After this step, one module builds an event's synced content from a task, decides whether a stored event needs a patch, and saves and reads that content back through the snapshot. Each of those fields is then added in one place. 06a's task snapshot decoder gets the same treatment, so neither decoder guesses date or datetime from the text. The existing tests pass unchanged. A direct test of the snapshot round trip is fine here, because the snapshot is this module's own seam.

- [ ] First step: one module owns an event's synced content: built from a task, compared, and saved and read back through the snapshot
- [ ] First step: no date-or-datetime guessing when snapshots are read back
- [ ] Description contains the description, project, labels, parent (when present) and task link
- [ ] Subtask event title is the plain subtask title
- [ ] Events are written with reminders overridden to none
- [ ] A calendar-side description edit doesn't change the task and is overwritten on the next cycle
- [ ] Changing the task's project, labels or parent updates the description
