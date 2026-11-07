---
status: accepted
date: 2026-10-22
---

# One sync item per task, history copies included

Each cycle first **joins** both sides' changes through the mapping into one sync item per task, then **reconciles** each sync item once. A sync item carries, per side, an optional change and an optional snapshot; a missing change means "unchanged this cycle", and non-existence is explicit (a task tombstone or an event deletion). The join does every store read before any decision; reconciliation reads nothing and calls no port, and returns intents that a separate write module performs. Facts that span sync items (the clock, config, project tree, parent tasks, completion activity) come from a read-only context built once per cycle.

This replaced two passes (event deletions, then tasks) that coordinated through shared id sets and flags and read a store the first pass had already changed. Every later rule (calendar edits, deletes and creates, colors, conflicts, resync) is "given this task, this event and these snapshots, decide", which the two-pass shape could only feed through more flags.

## Consequences

- A recurring task's **history copies belong to its sync item**, not to separate items, so a recurring completion from either side is decided in one place. The mapping is event → (task, live event or history copy).
- Task-only (a new task) and event-only (a new calendar event) are cases of the one reconciliation, not separate code paths.
