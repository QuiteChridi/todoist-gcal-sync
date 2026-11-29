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
The event color that marks a completed task's event, Basil unless configured. Giving an open event this color completes the task; taking it off a completed event reopens the task.
_Avoid_: Basil, green, done color

**Completed prefix**:
The mark in front of a completed task's event title, ✓ unless configured. Read back from a title, it is ignored.
_Avoid_: Check mark, tick

**History copy**:
An event in the completed color and with the completed prefix, left at the old date when an occurrence of a recurring task is completed. It is a fixed record: every edit to it is overwritten, and only a change of the completed color or prefix repaints it.
_Avoid_: Archive event, completed copy

**Floating time**:
A task's due time with no time zone of its own, such as "9:00" typed in Todoist: wall-clock time wherever the user is. The sync places it in the Todoist account's time zone, and moves its event when that zone changes. A due time with a time zone chosen for the task is a fixed time instead, one exact moment.
_Avoid_: Local time, naive time

**New-task project**:
The project that a task created from an event the user created in the calendar goes into, the Inbox unless configured. Every cycle fails while it names no project, more than one, or an excluded one.
_Avoid_: Default project, target project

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
