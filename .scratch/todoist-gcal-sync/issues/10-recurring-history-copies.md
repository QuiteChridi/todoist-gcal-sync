# 10: Recurring tasks and history copies

**What to build:** A recurring task shows only its next occurrence. When an occurrence is completed, a green ✓ **history copy** event is left at the old date, and the live event moves to the next due date. Completions are detected via `/activities`, or by a due date that advanced while the task stayed unchecked, following the behavior recorded in ticket 01. History copies are marked in the event's private extended properties so they can be told apart from the live event. The adapters are extended with `/activities`.

**Blocked by:** 09

**Status:** done

- [x] Recurring task → exactly one live event at the next occurrence
- [x] Completing an occurrence → a Basil `✓ ` history copy at the old date, and the live event moved to the new date
- [x] Detection works through activity, and also through a due date that advanced while `checked` stayed false, with no duplicate history copy when both signals appear
- [x] History copies are marked as such and stored in the state store
- [x] History copies follow the history window

## Comments

**2026-10-22 (agent):** Decided with the user in the architecture review (see 06a): history copies belong to their task's sync item, not to separate items. This ticket adds them to the sync item and changes the mapping from one event per task to event → (task, live or history copy).

**2026-10-22 (agent):** Implemented. Deviation from the ticket text: the "due date advanced while unchecked" signal is detected through `completed_count` rising (ticket 01, finding 3), not through the due date alone. A due date that only moves forward is also what a user reschedule looks like, and would leave bogus green copies. The occurrence date then comes from `/activities`, or from the snapshot's due date when the activity log doesn't have the completion yet. Copies are keyed by (task, occurrence start) in the `history_copies` table, which makes both signals idempotent. Edits to history copies are ignored for now; overwriting them is ticket 13.
