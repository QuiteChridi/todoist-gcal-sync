# 02: Check whether rescheduling keeps a recurring task's recurrence

**What to build:** A short script, run against my real Todoist account on a throwaway recurring task, that reschedules it the way the sync will when an event is moved in the calendar. Try the new date alone, and the new date plus the original recurrence `string` and `lang`, for both date-only and datetime due dates. Record whether `is_recurring` stays true and what the next occurrence becomes.

**Blocked by:** None (can start immediately)

**Status:** done

- [x] Script exists and cleans up its throwaway task
- [x] Findings recorded under `## Comments` for each variant (date-only and datetime; with and without the recurrence string)
- [x] The update shape that keeps the recurrence is stated explicitly, so ticket 11 can use it

## Comments

**2026-10-17 (agent):** Added `scripts/probe_recurring_reschedule.py`. It creates a throwaway project with six recurring tasks (`every day` and `every day at 10:00`). Each task is moved 3 days out (to 14:30 for the timed ones) with `item_update`, sending either the new `date` alone, the date plus the original `string`/`lang`, or the date plus `is_recurring: true`. The script records `due` after the update and again after one `item_close` (the next occurrence), prints a Markdown summary, and deletes the project. It hasn't been run yet because this container has no `~/.config/todoist-gcal-sync/.env`. Run it with the token available and paste the output here; that gives the findings and the update shape for ticket 11.

### 2026-10-17: probe results

Ran `uv run python scripts/probe_recurring_reschedule.py` against the real account. Each task was moved from its current occurrence to 2026-10-20 (14:30 for timed tasks) with `item_update`, and then closed once.

| Variant | `due` sent | After update | After one close | Recurrence kept? |
|---|---|---|---|---|
| date only | `{date: "2026-10-20"}` | `string: "2026-10-20"`, `is_recurring: false` | task **checked** | no |
| date + string/lang | `{date: "2026-10-20", string: "every day", lang: "en"}` | `date: 2026-10-20`, `string: "every day"`, `is_recurring: true` | not checked, next = **2026-10-21** | **yes** |
| date + is_recurring | `{date: "2026-10-20", is_recurring: true}` | `string: "2026-10-20"`, `is_recurring: true` (!) | task **checked**, `is_recurring: false` | no |
| datetime only | `{date: "2026-10-20T14:30:00"}` | `string: "2026-10-20 14:30"`, `is_recurring: false` | task **checked** (see note) | no |
| datetime + string/lang | `{date: "2026-10-20T14:30:00", string: "every day at 10:00", lang: "en"}` | `date: …T14:30:00`, `string: "every day at 10:00"`, `is_recurring: true` | not checked, next = **2026-10-21T10:00:00** | **yes** |
| datetime + is_recurring | `{date: "2026-10-20T14:30:00", is_recurring: true}` | `string: "2026-10-20 14:30"`, `is_recurring: true` (!) | task **checked**, `is_recurring: false` | no |

**The update shape that keeps the recurrence (for ticket 11):** send the new date together with the task's current recurrence `string` and `lang`:

```json
{"type": "item_update", "args": {"id": "<task id>", "due": {"date": "<YYYY-MM-DD or YYYY-MM-DDTHH:MM:SS>", "string": "<due.string>", "lang": "<due.lang>"}}}
```

Todoist uses `date` for the current occurrence and keeps `string` as the rule. Notes:

- **Sending the date alone turns the task into a one-off.** The string is replaced by the date, `is_recurring` becomes `false`, and the next close checks the task for good.
- **`is_recurring: true` is a trap.** Todoist echoes the flag back, but the string is still replaced by the date, so the rule is gone. The next close checks the task and flips the flag to `false`. Don't rely on `is_recurring` after an update. Check that `string` still holds the rule.
- **A new time only moves that one occurrence.** A timed task moved to 14:30 had its next occurrence back at 10:00, because the rule still says `at 10:00`. So when ticket 11 moves a recurring task's event to a new time, the live event will jump back to the rule's time after the next completion. That matches how Todoist behaves when you reschedule in the app.
- **Switching between all-day and timed** is covered in the second run below.
- The odd "datetime only" close result from this run didn't reproduce in the second run (see below).

**What the Todoist fake should do (ticket 11):** see the updated version at the end of the second run below.

### 2026-10-17: second run (all-day ↔ timed switches, odd result re-checked)

Same script, extended with four variants that switch a recurring task between all-day and timed, and a second read of every task 5 seconds after the closes. Each task was moved to 2026-10-20 (14:30 when moved to a time).

| Variant | Rule sent | After update | Next occurrence after one close |
|---|---|---|---|
| all-day → timed | original `every day` | `2026-10-20T14:30:00`, rule `every day` | **`2026-10-21T14:30:00`** (stays timed) |
| all-day → timed | rewritten `every day at 14:30` | `2026-10-20T14:30:00`, rule `every day at 14:30` | `2026-10-21T14:30:00` |
| timed → all-day | original `every day at 10:00` | `2026-10-20` (all-day), rule `every day at 10:00` | **`2026-10-21T10:00:00`** (timed again) |
| timed → all-day | rewritten `every day` | `2026-10-20`, rule `every day` | `2026-10-21` (stays all-day) |

All four kept `is_recurring: true` and an unchecked task, and every re-read 5 seconds later matched the first read.

**How switching works:** the date sent for the moved occurrence always applies. For the occurrences after it, Todoist takes the time of day from the rule if the rule has one. If the rule has no time, it carries forward the moved occurrence's time, or the lack of one. So with the original rule:
- **All-day → timed (rule without a time):** permanent. Later occurrences keep the new time, and later moves to other times carry forward the same way.
- **Timed → all-day (rule with a time):** only that occurrence. The next one is back at the rule's time. This is the same as moving a timed recurring task to a new time (first run).

**Recommendation for ticket 11:** keep the single update shape `{date, string: <current due.string>, lang: <current due.lang>}` for every move, including all-day ↔ timed switches. Don't rewrite the rule. A rewritten string makes switches permanent in both directions, but it means editing natural-language rules such as `every mon at 9am, wed at 5pm`. That's fragile, and it changes the rule itself, which the calendar can't show. Living with the asymmetry above is cheaper. If ticket 11 decides otherwise, the rewritten shapes do work for the simple `every day` / `every day at HH:MM` cases.

**The odd result didn't reproduce.** This time "datetime only" behaved exactly like "date only": a one-off that stays at `2026-10-20T14:30:00` and is checked on close, with no change on re-read. The first run's `GET /tasks/{id}`, which returned the original recurring due after the close, was a one-time glitch (maybe a stale read). It doesn't affect the chosen shape.

**What the Todoist fake should do (ticket 11, replaces the version above):** on `item_update` of a recurring task, keep the recurrence only if `due.string` is a rule string. A `due` without one (with or without `is_recurring`) makes the task non-recurring, with `string` set to the date. A recurring close advances from the moved date by the rule. The next occurrence takes its time of day from the rule if the rule has one. Otherwise it keeps the moved occurrence's time, or stays date-only.
