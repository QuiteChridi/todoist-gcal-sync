# 01: Check whether Todoist incremental sync reports completed and deleted tasks

**What to build:** A short script, run against my real Todoist account, that records what incremental `/sync` (with a `sync_token`) returns after I complete a task, delete a task, remove a task's date, and complete one occurrence of a recurring task. Also check what `/tasks/completed/by_completion_date` and `/activities` return for the same actions. Write the findings below so the Todoist fake can be built to behave the same way.

**Blocked by:** None (can start immediately)

**Status:** ready-for-human

- [ ] Script exists and runs with the Todoist token from `.env`
- [ ] Findings recorded under `## Comments`: is `checked` reported? is `is_deleted` reported? what changes for a recurring completion (is `checked` still false, does the due date advance, what does `/activities` show)?
- [ ] Representative response payloads saved as fixtures for adapter tests (personal data removed)
- [ ] Any deviation from docs/Spec.md's assumptions is called out
