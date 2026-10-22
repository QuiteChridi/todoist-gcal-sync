# 13: Calendar color and locked events

**What to build:** Color in the calendar controls completion. Setting an open task's event to Basil completes the task. Changing a completed event's color away from Basil reopens it. For completed events, every other edit (move, resize, rename, all-day switch) is ignored and overwritten with the task's state. History copies ignore all edits, including color, and are restored on the next sync. The adapters are extended with `item_close` and `item_uncomplete`.

**Blocked by:** 10, 11

**Status:** done

- [x] Open event set to Basil → task completed, event gets the `✓ ` prefix
- [x] Completed event color changed away from Basil → task reopened, prefix removed
- [x] Completed event moved, renamed or resized → no Todoist change, event restored
- [x] History copy edited in any way (including color) → no Todoist change, event restored
- [x] Completing a recurring task's live event from the calendar → behaves like a Todoist-side recurring completion (history copy plus moved live event)
- [x] Adapter coverage for `item_close` and `item_uncomplete`
