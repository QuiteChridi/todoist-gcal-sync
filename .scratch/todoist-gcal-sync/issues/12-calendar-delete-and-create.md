# 12: Deleting and creating events in the calendar

**What to build:** Deleting an event in the calendar removes the task's due date and keeps the task in Todoist. Creating a new event in the "Todoist" calendar creates a task in Inbox with the event's title, date or time, and duration. The new task's id is written back to the event's `todoistId`, so the two are mapped from then on. The adapters are extended with `item_add`.

**Blocked by:** 11

**Status:** ready-for-agent

- [x] Event deleted → task kept, due date removed, mapping cleared (done in ticket 06)
- [ ] New timed event → Inbox task with title, datetime and duration; new all-day event → Inbox task with a date only
- [ ] The created event gets `todoistId` and later cycles treat it as a normal mapped event, with no duplicate task
- [ ] Adapter coverage for `item_add`

## Comments

**2026-10-19 (agent):** Event deletion was done in ticket 06 at the user's request, including latest-change-wins against a task edit in the same cycle. See ticket 06's comments. What's left here is creating tasks from new events and `item_add`.
