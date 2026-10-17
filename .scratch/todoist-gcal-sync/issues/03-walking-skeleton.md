# 03: Minimal end-to-end skeleton: one timed task becomes one event

**What to build:** The smallest end-to-end sync. A `uv`-managed Python project with config loading from `config.yaml`, a sync engine with a single "run one cycle" entry point (Todoist port, Calendar port, state store, config, clock), in-memory fakes for both ports, and a SQLite state store. A dated, timed task in Todoist produces a timed event in the calendar that stores the task id in `extendedProperties.private.todoistId`. Running the cycle again makes no writes (echo suppression). With dry-run on, the cycle logs the planned writes and changes nothing, including tokens and snapshots.

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] pytest suite runs with `uv run pytest`, and all tests go through the cycle entry point
- [ ] Fakes issue sync tokens and return only what changed since the token
- [ ] Timed task → timed event with `todoistId`, mapping stored in SQLite
- [ ] Second cycle with no user changes → zero writes on both sides
- [ ] Dry-run: planned writes logged, fakes unchanged, tokens and snapshots not advanced
- [ ] Tests read as behavior (given tasks/events → after cycle, tasks/events look like this)
