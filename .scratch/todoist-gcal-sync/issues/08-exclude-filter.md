# 08: Exclude list and `@nocal` filter

**What to build:** Only tasks in scope are synced. Projects named in the exclude list in `config.yaml` are excluded, along with all their sub-projects. Exclude-list names that don't match any project produce a warning in the log. Listing Inbox in the exclude list is a config error. Tasks with the exclude label (default `@nocal`) are never synced. When a task leaves the filter (moved into an excluded project or given `@nocal`), its event is deleted; when it enters the filter, its event is created.

**Blocked by:** 06

**Status:** ready-for-agent

- [ ] Tasks in excluded projects and their sub-projects (at any depth) produce no events
- [ ] Unknown excluded project name → warning logged, sync continues
- [ ] Inbox in the exclude list → startup fails with a clear config error
- [ ] Task with `@nocal` → no event; adding `@nocal` → event deleted; removing it → event created
- [ ] Moving a task into an excluded project → event deleted; moving it out → event created
