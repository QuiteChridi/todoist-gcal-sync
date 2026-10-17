# 14: Conflict resolution

**What to build:** When the same task and event both changed since the last sync, the side with the most recent modification wins (Todoist `updated_at` vs event `updated`), and the other side is overwritten to match. Tested with the injected clock.

**Blocked by:** 11

**Status:** ready-for-agent

- [ ] Both sides changed, Todoist newer → event overwritten from the task
- [ ] Both sides changed, calendar newer → task updated from the event
- [ ] Conflicts involving completion (one side completes, the other moves) resolve by the same rule
- [ ] No echo after a conflict is resolved
