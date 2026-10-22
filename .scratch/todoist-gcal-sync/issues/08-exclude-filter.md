# 08: Exclude list and `@nocal` filter

**What to build:** Only tasks in scope are synced. Projects named in the exclude list in `config.yaml` are excluded, along with all their sub-projects. Exclude-list names that don't match any project produce a warning in the log. Listing Inbox in the exclude list is a config error. Tasks with the exclude label (default `@nocal`) are never synced. When a task leaves the filter (moved into an excluded project or given `@nocal`), its event is deleted; when it enters the filter, its event is created.

Changing what is in scope must also reach tasks that haven't changed since. Incremental sync only reports changed tasks, so a task that was out of scope when the token last advanced is never looked at again. This already happened when 06 started syncing date-only tasks: the date-only tasks that existed before the upgrade got no events until the Todoist token was cleared by hand. The engine stores a fingerprint of the sync rules and the scope config (exclude list, exclude label, default duration) in the state, and does one full Todoist read when it changes. A full read is safe: mapped tasks compare equal to their snapshots and cause no writes.

**Blocked by:** 06

**Status:** ready-for-agent

- [ ] Tasks in excluded projects and their sub-projects (at any depth) produce no events
- [ ] Unknown excluded project name → warning logged, sync continues
- [ ] Inbox in the exclude list → startup fails with a clear config error
- [ ] Task with `@nocal` → no event; adding `@nocal` → event deleted; removing it → event created
- [ ] Moving a task into an excluded project → event deleted; moving it out → event created
- [ ] Changing the exclude list or label, or upgrading to rules that sync more tasks → the next cycle reads all of Todoist once; existing tasks entering or leaving scope get their events created or deleted, with no writes for the others

## Comments

**2026-10-22 (agent, from ticket 07):** 07 changed what events contain (description, no reminders), but only events whose task changes get the new content. Have the fingerprint include a version of the event-content rules, so 07's change triggers one full read too. Then every existing event is patched once.
