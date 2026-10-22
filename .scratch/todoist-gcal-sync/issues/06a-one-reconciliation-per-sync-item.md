# 06a: One reconciliation per sync item

**What to build:** A refactor with no change in behavior. Today `run_cycle` runs two passes: a deletion pass (`_apply_event_deletions`) and a task pass (`_sync_task`). They coordinate through the returned `undated` and `events_gone` id sets and an `event_gone` flag, and the task pass reads a store the deletion pass has already changed. Replace that with: first **join** both sides' changes through the mapping into one **sync item** per task (see `GLOSSARY.md`), then **reconcile** each sync item once, deciding its outcome from the sync item alone. Tickets 11–15 are all "given this task, this event and these snapshots, decide", and the two-pass shape can only feed them through more sets and flags.

**Blocked by:** 06

**Status:** ready-for-agent

- [ ] `run_cycle` reads both sides, joins the changes into sync items, reconciles each one, and applies its outcome
- [ ] A sync item carries, for each side, an optional change and an optional snapshot. A missing change means "unchanged this cycle", not "doesn't exist". Non-existence is explicit: a task tombstone (`is_deleted`) or an event deletion.
- [ ] Every store read happens in the join, before any decision. Reconciliation never reads the store and never calls a port.
- [ ] Reconciliation returns an outcome per sync item (e.g. insert, patch or delete the event; remove the due date; forget the mapping). A small applier in `engine.py` performs it right after the sync item is decided, and keeps today's dry-run branches. 06b replaces it.
- [ ] The `undated` and `events_gone` sets and the `event_gone` flag are gone. The "later change wins" rule for a deleted event (today `engine.py:77-82`) is decided inside the reconciliation.
- [ ] The join takes a "this listing was complete" fact. After a complete calendar listing, a mapped event that is missing counts as deleted. It only needs to be expressible here; ticket 15 builds on it.
- [ ] Every existing test in `tests/test_sync_cycle.py` passes unchanged. No new tests, and no direct tests of the join or the reconciliation.

## Decisions

Agreed with the user on 2026-10-22, from the architecture review (candidate A).

- **History copies belong to their task's sync item**, not to separate items. This lets a recurring completion from either side (tickets 10 and 13) be decided inside one sync item. 06a leaves history copies out and keeps the mapping schema as it is (one event per task). Ticket 10 adds the history copies to the sync item and changes the mapping to event → (task, live or history copy).
- **One sync item type with optional sides**, keyed by task. Task-only (a new task) and event-only (a new calendar event, ticket 12) are cases inside the one reconciliation, not separate code paths.
- **Task snapshots are read now.** They are written today but never read. They become the task side's last known state when Todoist reports no change.
- **Facts that span sync items come from a read-only context** built once per cycle before reconciliation: the clock and config today; later the parent task (07), the project tree (08), the history window (09), and completion activity (10).
- **Order:** 06a, then 06b (one write module for dry run), before ticket 07, since 07–09 all change the reconciliation.
- **Code stays in `engine.py`.** The spec puts all sync rules there. A split can wait until a later ticket makes it painful.
- **Tests stay at the `run_cycle` seam.** The spec says tests never assert on planner output, so the outcome type is internal.

## Where to look

- `src/todoist_gcal_sync/engine.py:18-49`: `run_cycle`, the two passes and the id sets
- `engine.py:52-89`: the deletion pass, including the "later change wins" rule
- `engine.py:92-128`: the task pass, and `event_gone` at `:102`
- `src/todoist_gcal_sync/state.py:54-91`: the store operations both passes use; task snapshots written at `:72-73` and never read
- `tests/test_sync_cycle.py:360-480`: the deletion interleavings the refactor must keep
