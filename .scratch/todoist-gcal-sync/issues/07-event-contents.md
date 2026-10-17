# 07: Event contents

**What to build:** Events carry useful, generated content. The description is built from the task's Todoist description, project, labels, parent task (if any), and the link `https://app.todoist.com/app/task/{id}`. A dated subtask's event is titled with just the subtask's title, and its parent appears in the description. Events have no notifications (the default reminders are overridden with an empty list). Edits to an event's description in the calendar are overwritten on the next sync and never read back.

**Blocked by:** 06

**Status:** ready-for-agent

- [ ] Description contains the description, project, labels, parent (when present) and task link
- [ ] Subtask event title is the plain subtask title
- [ ] Events are written with reminders overridden to none
- [ ] A calendar-side description edit doesn't change the task and is overwritten on the next cycle
- [ ] Changing the task's project, labels or parent updates the description
