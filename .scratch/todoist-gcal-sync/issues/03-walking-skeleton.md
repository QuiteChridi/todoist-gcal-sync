# 03: Minimal end-to-end skeleton: one timed task becomes one event

**What to build:** The smallest end-to-end sync. A `uv`-managed Python project with config loading from `config.yaml`, a sync engine with a single "run one cycle" entry point (Todoist port, Calendar port, state store, config, clock), in-memory fakes for both ports, and a SQLite state store. A dated, timed task in Todoist produces a timed event in the calendar that stores the task id in `extendedProperties.private.todoistId`. Running the cycle again makes no writes (echo suppression). With dry-run on, the cycle logs the planned writes and changes nothing, including tokens and snapshots.

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [x] pytest suite runs with `uv run pytest`, and all tests go through the cycle entry point
- [x] Fakes issue sync tokens and return only what changed since the token
- [x] Timed task → timed event with `todoistId`, mapping stored in SQLite
- [x] Second cycle with no user changes → zero writes on both sides
- [x] Dry-run: planned writes logged, fakes unchanged, tokens and snapshots not advanced
- [x] Tests read as behavior (given tasks/events → after cycle, tasks/events look like this)

## Comments

**2026-10-17 (agent):** Implemented: `run_cycle` in `src/todoist_gcal_sync/engine.py`, fakes in `tests/fakes.py`, tests in `tests/test_sync_cycle.py`. Notes for later tickets:
- The engine fetches calendar changes but doesn't act on them yet. Echo suppression against event snapshots belongs to ticket 11.
- Tasks that already have a mapping are skipped, so a retried cycle doesn't create duplicates. Ticket 06 replaces the skip with updates.
- The devcontainer's system Python is `python3.14-minimal` (no `shlex`, `sqlite3`, `venv`). `UV_MANAGED_PYTHON=1` in `devcontainer.json` makes uv use its own full build.
