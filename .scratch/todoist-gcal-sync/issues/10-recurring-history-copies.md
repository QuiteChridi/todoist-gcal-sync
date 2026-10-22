# 10: Recurring tasks and history copies

**What to build:** A recurring task shows only its next occurrence. When an occurrence is completed, a green ✓ **history copy** event is left at the old date, and the live event moves to the next due date. Completions are detected via `/activities`, or by a due date that advanced while the task stayed unchecked, following the behavior recorded in ticket 01. History copies are marked in the event's private extended properties so they can be told apart from the live event. The adapters are extended with `/activities`.

**Blocked by:** 09

**Status:** ready-for-agent

- [ ] Recurring task → exactly one live event at the next occurrence
- [ ] Completing an occurrence → a Basil `✓ ` history copy at the old date, and the live event moved to the new date
- [ ] Detection works through activity, and also through a due date that advanced while `checked` stayed false, with no duplicate history copy when both signals appear
- [ ] History copies are marked as such and stored in the state store
- [ ] History copies follow the history window

## Comments

**2026-10-22 (agent):** Decided with the user in the architecture review (see 06a): history copies belong to their task's sync item, not to separate items. This ticket adds them to the sync item and changes the mapping from one event per task to event → (task, live or history copy).
