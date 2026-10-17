# 06: Full lifecycle of open tasks, Todoist to Calendar

**What to build:** Every change to an open, dated task in Todoist is mirrored to the calendar. Date-only tasks become all-day events. Timed tasks use their duration, or 1h if they have none. Changes to the title, date, time or duration update the event. Removing the date or deleting the task deletes the event; adding a date to an undated task creates one. Times use the Todoist account's time zone. Sync tokens and snapshots only advance after the cycle's writes succeed, so a failed cycle is retried safely. The Todoist fake follows the incremental-sync behavior recorded in ticket 01, and the adapters are extended with the calls this ticket needs (patch and delete).

**Blocked by:** 01, 03

**Status:** ready-for-agent

- [ ] Date-only → all-day; datetime → timed with duration, or the default from config (1h)
- [ ] Title, date, time and duration changes update the event
- [ ] Removing the date → event deleted; adding a date → event created; deleting the task → event deleted
- [ ] Account time zone respected (tested with a non-UTC zone)
- [ ] A write failure partway through a cycle → next cycle completes the work without duplicates
- [ ] Adapter coverage for event patch and delete
