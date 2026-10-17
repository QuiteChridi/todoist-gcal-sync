# 02: Check whether rescheduling keeps a recurring task's recurrence

**What to build:** A short script, run against my real Todoist account on a throwaway recurring task, that reschedules it the way the sync will when an event is moved in the calendar. Try the new date alone, and the new date plus the original recurrence `string` and `lang`, for both date-only and datetime due dates. Record whether `is_recurring` stays true and what the next occurrence becomes.

**Blocked by:** None (can start immediately)

**Status:** ready-for-human

- [ ] Script exists and cleans up its throwaway task
- [ ] Findings recorded under `## Comments` for each variant (date-only and datetime; with and without the recurrence string)
- [ ] The update shape that keeps the recurrence is stated explicitly, so ticket 11 can use it
