# Todoist ↔ Google Calendar sync

A self-hosted two-way sync between one Todoist account and the dedicated "Todoist" calendar in Google Calendar.

## Language

**Sync item**:
One unit of reconciliation in a cycle: a task, its live event, its history copies, and their snapshots. Either side may be missing, as with a new calendar event that has no task yet.
_Avoid_: Pair, item (Todoist's own word for a task), entry

**Live event**:
The one event that shows a task's current state, at its current or next due date.
_Avoid_: Main event, current event

**Completed color**:
Basil, the green that marks a completed task's event. Giving an open event this color completes the task; taking it off a completed event reopens the task.
_Avoid_: Basil, green, done color

**History copy**:
A green ✓ event left at the old date when an occurrence of a recurring task is completed. It is a fixed record: every edit to it is overwritten.
_Avoid_: Archive event, completed copy

**Mapping**:
The record of which task each synced event belongs to.
_Avoid_: Link, binding

**Snapshot**:
The last-synced state of a task or an event, as the sync last wrote or saw it.
_Avoid_: Cache, last state

**Adoption**:
Taking on an event that the sync's own earlier write created but that has no mapping, because the state was lost or a cycle failed before recording it. The event is then treated as already synced.
_Avoid_: Recovery, reclaim, import

**Echo**:
A change the sync sees that is its own earlier write coming back, not a user change.
_Avoid_: Loopback, self-change
