# 09: Completion color and history window

**What to build:** Completed tasks stay visible as green history. Completing a task sets its event to `colorId` 10 (Basil) and prefixes the title with `✓ `. Reopening the task removes the color (so the event uses the calendar color again) and the prefix. Completed tasks are read from `/tasks/completed/by_completion_date`. Events older than the history window (default 30 days) are left alone and no longer synced. The adapters are extended with the completed-tasks endpoint.

**Blocked by:** 06

**Status:** ready-for-agent

- [ ] Open task event has no `colorId`; completed task event has `colorId` 10 and a `✓ ` prefix
- [ ] Reopening the task reverses both
- [ ] Changes to tasks completed more than the history window ago don't touch their events
- [ ] Old events outside the window aren't reprocessed or deleted
- [ ] Adapter coverage for the completed-tasks endpoint
