---
status: accepted
date: 2026-10-17
---

# Test at the cycle entry point with realistic fakes and real SQLite

Tests check externally visible behavior: what the tasks and events look like after one or more cycles. They never assert on planner output, internal outcomes or SQL rows, so the engine can be restructured freely.

- **Main seam: the cycle entry point.** Todoist and Google Calendar are replaced by in-memory fakes that behave like the real APIs where the engine can tell (sync tokens, incremental changes, blanked deletion tombstones, recurring tasks that advance on completion, Google's 410 Gone). The fakes copy behavior measured against the real APIs by the probe scripts in `scripts/`, and their docstrings say which. The state store is real SQLite, and the clock is injected. Almost every rule is tested here.
- **Thin seam: the real adapters.** They are tested against recorded or hand-written HTTP payloads (`tests/fixtures/`) with no network access, and check only the translation between the API and the port's domain types. No sync logic is tested at this level.
- **No automated seam: the real APIs.** Questions about how they behave are answered by running a probe script against real accounts, and the fakes are adjusted to match.
