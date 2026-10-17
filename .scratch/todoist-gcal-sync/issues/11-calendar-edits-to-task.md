# 11: Calendar edits update the task

**What to build:** Edits to an open task's event in the calendar flow back to Todoist. Moving the event updates the due date/time. Resizing updates the task's `duration`. Switching between all-day and timed switches the due between date-only and datetime. Renaming updates the task title, with any `✓ ` prefix stripped. Moving the event of a recurring task keeps its recurrence, using the update shape found in ticket 02. Writes go out as batched Todoist sync commands, and the resulting state is snapshotted so the next cycle sees no echo.

**Blocked by:** 02, 06

**Status:** ready-for-agent

- [ ] Move → due date/time updated; resize → duration updated
- [ ] All-day ↔ timed → date-only ↔ datetime due
- [ ] Rename → task title updated, `✓ ` prefix stripped
- [ ] Moving a recurring task's event → due updated and the task is still recurring
- [ ] No echo: the cycle after a calendar edit makes no writes
- [ ] Adapter coverage for batched `item_update`
