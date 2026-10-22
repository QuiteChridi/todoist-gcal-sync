# Spec: Todoist ↔ Google Calendar two-way sync

**Status:** ready-for-agent

Source: `docs/Spec.md` (design agreed 2026-10-16). This spec builds on that document and adds the test seams agreed on 2026-10-17.

## Problem Statement

I plan my day in Google Calendar, but my tasks live in Todoist. Todoist's native Google Calendar integration syncs every project, so private or noisy projects fill up my calendar and I can't leave them out. It also can't make completed tasks visually different: it only adds a ✓ prefix. And new calendar events don't create tasks. The paid tools I found either can't exclude projects, can't recolor completed tasks, or cost money and are closed source. I want a free, self-hosted two-way sync that respects an exclude list and shows completed tasks in green.

## Solution

A small Python service runs as a Docker Compose container on my VPS. Every 2 minutes it syncs my Todoist account with a dedicated Google Calendar called "Todoist" in both directions:

- Dated tasks become events. Tasks with a time become timed events, and tasks with only a date become all-day events. Tasks in excluded projects, tasks with the `@nocal` label, and undated tasks are not synced.
- Completed tasks turn green (Basil) and get a `✓ ` title prefix. They stay visible for 30 days.
- When a recurring task is completed, a green ✓ **history copy** is left at the old date, and the live event moves to the next occurrence.
- Changes in the calendar flow back to Todoist. Moving, resizing, renaming, switching between all-day and timed, and changing the color to or from Basil all update the task. Deleting an event removes the task's due date. Creating an event creates an Inbox task.
- If both sides changed the same item, the most recent change wins. The sync recognizes its own writes and doesn't send them back.
- A dry-run mode logs every planned write without making it. healthchecks.io emails me if the sync stops running.

## User Stories

### Syncing Todoist to the calendar

1. As a Todoist user, I want every task with a date and time to appear as a timed event in the "Todoist" calendar, so that I can see my scheduled work next to my appointments.
2. As a Todoist user, I want every task with only a date to appear as an all-day event, so that day-level tasks are visible without blocking time.
3. As a Todoist user, I want tasks without a date to stay out of the calendar, so that my calendar only shows scheduled work.
4. As a Todoist user, I want a timed task that has a duration to produce an event of that length, so that the calendar shows how much time I set aside.
5. As a Todoist user, I want a timed task without a duration to produce a 1-hour event, so that it shows up as a visible block.
6. As a Todoist user, I want a new dated task to appear in the calendar within about 2 minutes, so that the calendar is current when I check it.
7. As a Todoist user, I want changes to a task's title, date, time or duration to update its event, so that the calendar matches Todoist.
8. As a Todoist user, I want a deleted task's event to be removed, so that deleted work doesn't clutter the calendar.
9. As a Todoist user, I want a task's event to be deleted when I remove the task's date, so that only scheduled work appears.
10. As a Todoist user, I want an event to appear when I add a date to an undated task, so that scheduling in Todoist is reflected in the calendar.
11. As a Todoist user, I want all times interpreted in my Todoist account's time zone, so that events land at the right time.

### Exclusions

12. As a Todoist user, I want to list project names in `config.yaml` whose tasks are never synced, so that private or noisy projects stay out of my calendar.
13. As a Todoist user, I want sub-projects of an excluded project to be excluded too, so that I don't have to list every sub-project.
14. As a Todoist user, I want a warning in the log when an excluded project name doesn't match any project, so that I notice typos and renamed projects.
15. As a Todoist user, I want tasks with the `@nocal` label never to be synced, so that I can exclude individual tasks from projects that are otherwise synced.
16. As a Todoist user, I want a task's event to be deleted when I move the task into an excluded project, so that exclusions apply immediately.
17. As a Todoist user, I want a task's event to be deleted when I add `@nocal`, so that I can hide a single task after the fact.
18. As a Todoist user, I want a task's event to appear when it leaves an excluded project or loses `@nocal`, so that re-including a task works the same way as excluding it.
19. As a Todoist user, I want Inbox never to be excluded, so that tasks created from the calendar keep their events (see Further Notes).

### Subtasks

20. As a Todoist user, I want a dated subtask to get its own event titled with just the subtask's title, so that titles stay short.
21. As a Todoist user, I want the parent task named in the subtask event's description, so that I can see the context when I open the event.

### Completion and color

22. As a Todoist user, I want open tasks' events to use the calendar's color, so that open work looks the same everywhere.
23. As a Todoist user, I want completing a task to make its event Basil green with a `✓ ` title prefix, so that I can see what I've done.
24. As a Todoist user, I want reopening a task to remove the green color and the `✓ ` prefix, so that the event shows as open again.
25. As a Todoist user, I want completed events kept for 30 days, so that I can look back at the past month's work.
26. As a Todoist user, I want events older than the history window left alone and no longer synced, so that the sync doesn't keep reprocessing old history.

### Recurring tasks

27. As a Todoist user, I want only the next occurrence of a recurring task shown in the calendar, so that recurring tasks don't fill the future with copies.
28. As a Todoist user, I want completing an occurrence to leave a green ✓ history copy at the old date, so that the history shows I did it.
29. As a Todoist user, I want the live event to move to the next occurrence when I complete one, so that the calendar shows what's due next.
30. As a Todoist user, I want recurring completions detected even when Todoist only advances the due date and leaves the task unchecked, so that history copies are never missed.
31. As a Todoist user, I want any edits I make to a history copy ignored, including color changes, so that history copies are a fixed record.

### Event contents

32. As a Todoist user, I want an event's description built from the task's Todoist description, project, labels, parent task (if any) and a link to the task, so that I have context and can jump to Todoist.
33. As a Todoist user, I want edits to an event's description ignored and overwritten on the next sync, so that the description is always generated from the task.
34. As a Todoist user, I want synced events to have no notifications, so that I'm not reminded by both Todoist and Calendar.
35. As the operator, I want each event to store its Todoist task id in its private extended properties, so that the task↔event mapping can be rebuilt if the state store is lost.

### Syncing the calendar to Todoist

36. As a calendar user, I want moving an event to update the task's due date and time, so that I can reschedule by dragging.
37. As a calendar user, I want moving the event of a recurring task to keep the task's recurrence, so that rescheduling one occurrence doesn't break the series.
38. As a calendar user, I want resizing an event to update the task's duration, so that I can set time estimates in the calendar.
39. As a calendar user, I want changing an event from timed to all-day to make the task date-only, and from all-day to timed to make the due date include a time, so that both sides stay consistent.
40. As a calendar user, I want renaming an event to rename the task, with any `✓ ` prefix stripped, so that I can edit titles where I'm looking.
41. As a calendar user, I want setting an event's color to Basil to complete the task, so that I can tick off work from the calendar.
42. As a calendar user, I want changing a completed event's color from Basil to anything else to reopen the task, so that I can undo a completion from the calendar.
43. As a calendar user, I want any edit to a completed event other than its color ignored and overwritten, so that completed tasks stay a fixed record.
44. As a calendar user, I want deleting an event to remove the task's due date but keep the task, so that removing something from my calendar never deletes work.
45. As a calendar user, I want creating an event in the "Todoist" calendar to create an Inbox task with the event's title, date or time, and duration, so that I can capture tasks while planning.

### Conflicts and echoes

46. As a user, I want the most recent change to win when the same item changed on both sides since the last sync, so that the outcome is predictable.
47. As the operator, I want the sync to recognize its own writes on both sides and not treat them as user changes, so that it doesn't loop or make redundant writes.
48. As the operator, I want a second sync cycle with no user changes to make no writes, so that the sync is cheap and calm when nothing has changed.

### Operations

49. As the operator, I want the service to run every 2 minutes in a container that restarts automatically, so that the sync keeps running without me.
50. As the operator, I want incremental syncs on both sides, using the Todoist `sync_token` and the Google `syncToken`, so that each cycle only fetches what changed.
51. As the operator, I want the sync to fall back to a full resync when Google returns 410 Gone, so that an expired sync token never breaks the sync.
52. As the operator, I want the mapping, the last-synced snapshots of both sides and both sync tokens kept in SQLite on a Docker volume, so that state survives restarts and rebuilds.
53. As the operator, I want the excluded projects, exclude label, default duration, interval, history window and dry-run flag configured in `config.yaml`, so that I can change behavior without touching code.
54. As the operator, I want the Todoist token, healthchecks.io URL and calendar id in `.env`, and the Google service-account key mounted as a file, so that secrets and account-specific settings are never committed.
55. As the operator, I want the sync to authenticate to Google with a service account that the calendar is shared with, so that there are no OAuth refresh tokens to expire.
56. As the operator, I want a dry-run mode that logs every planned write on both sides without making it, so that I can check the plan before going live.
57. As the operator, I want a healthchecks.io ping after every successful cycle, so that I get an email when the sync stops and when it recovers.
58. As the operator, I want a failed cycle to skip the ping and log the error, so that problems are visible and alerts fire.
59. As the operator, I want to deploy with `git pull && docker compose up -d --build`, so that deployment stays simple.
60. As the operator, I want a written rollout procedure (disconnect the native integration, create and share the calendar, run in dry-run, switch to live), so that cutting over is safe.

## Implementation Decisions

### Modules

- **Sync engine (deep module):** a single "run one cycle" entry point. It takes the Todoist port, the Calendar port, the state store, the config and a clock. It pulls incremental changes from both sides, diffs them against the stored snapshots to classify each change as user, echo or conflict, and applies the rules. All sync rules live here. The rules hand their writes to a write module, which writes to both sides and updates the state store, or only logs in dry-run.
- **Todoist port and adapter:** the port uses domain terms: fetch changes since a token, fetch recently completed tasks, fetch recurring-completion activity, and apply a batch of task commands (update, close, uncomplete, add). The adapter implements it against the Todoist API v1: incremental `/sync`, `/tasks/completed/by_completion_date`, `/activities`, and batched sync commands.
- **Calendar port and adapter:** the port supports listing changed events since a token (signalling "token expired" separately from errors), and inserting, patching and deleting events. The adapter implements it with the Google Calendar API and a service account, using `events.list` with `syncToken` and mapping 410 Gone to "token expired".
- **State store:** SQLite holds the task↔event mapping, the last-synced snapshot of each task and each event (including the etag or `updated` value used for echo suppression), whether each event is a history copy, and both sync tokens.
- **Config loader:** reads `config.yaml` and `.env`. It validates the config and warns about unknown excluded project names once the project list is known.
- **Runner:** the process entry point. It loops at the configured interval, calls the sync engine, pings healthchecks.io on success, and logs failures.
- **Packaging:** the project is managed with `uv` and ships with a Dockerfile and a Docker Compose service (`restart: unless-stopped`, a volume for SQLite, and the key file mounted).

### Mapping rules

- A task is in scope when it has a due date, it isn't in an excluded project or one of its descendants, and it doesn't have the exclude label.
- Due datetime → timed event lasting the task's duration (1h if it has none). Due date only → all-day event.
- Open task → no `colorId` and the plain title. Completed task → `colorId` 10 (Basil) and a `✓ ` title prefix.
- Events have no reminders: the default notifications are explicitly overridden with an empty list.
- The description is generated one way from the task's description, project, labels, parent and the link `https://app.todoist.com/app/task/{id}`. It is never read back.
- The task id is stored in `extendedProperties.private.todoistId`. History copies are marked so they can be recognized when the mapping is rebuilt.
- Events whose date is older than the history window are ignored.

### Two-way rules

- Calendar → Todoist changes are detected by diffing the event against its stored snapshot. Each changed field (date/time, duration, all-day flag, title, color) maps to the Todoist command in the docs/Spec.md table.
- Moving the event of a recurring task sends the new date together with the original recurrence `string` and `lang`.
- Deleting an event removes the task's due date and doesn't delete the task. A new event with no `todoistId` and no mapping creates an Inbox task, and the new task's id is written back to the event.
- For a completed event, only a color change away from Basil takes effect. Any other change is overwritten with the task's state. All changes to history copies are overwritten.
- Conflict resolution: when both sides changed since the last snapshot, the change with the later timestamp wins (Todoist `updated_at` vs event `updated`).
- Echo suppression: after each write, the resulting task and event are stored as the new snapshot. A change that matches the stored snapshot (or the stored etag) is treated as an echo.
- Recurring completion is detected through completion activity, or through a due date that moved forward while the task stayed unchecked. Either one creates a history copy and moves the live event.

### Operations

- Each cycle is independent. If a cycle fails partway, nothing it hadn't confirmed is recorded, so the next cycle retries safely. Sync tokens are only advanced after the cycle's writes succeed.
- In dry-run, every planned write is logged and none are performed. Sync tokens and snapshots are not advanced, so switching to live repeats the same plan.

## Testing Decisions

- **What makes a good test:** it checks externally visible behavior, meaning the resulting tasks and events after one or more cycles. It never asserts on internal structures, planner output or SQL rows. Tests should read like the rules in docs/Spec.md: "given this task and this event, after a cycle Todoist and Calendar look like this."
- **Seam 1 (main): the sync engine's cycle entry point.** Both external services are replaced by in-memory fakes that behave like the real APIs: they issue sync tokens, return incremental changes (including `checked` and `is_deleted`), advance the due dates of recurring tasks when an occurrence is completed, and can simulate Google's 410. The state store is real SQLite (in-memory or a temp file). The clock is injected so conflict ordering and the history window can be controlled. Almost every user story is tested here: filtering and exclusion, the subtask title and description, completion color and prefix, history copies, the Calendar → Todoist table, conflicts, echo suppression (a second cycle makes no writes), 410 → full resync, dry-run (the plan is logged and the fakes are unchanged), and rebuilding the mapping from `todoistId`.
- **Seam 2 (thin): the real adapters.** They are tested against recorded or hand-written HTTP payloads without network access. They check only that requests and responses are translated correctly between the API and the port's domain types. There is no sync logic at this level.
- **No automated seam: the real APIs.** The "Risks to verify early" checks are run manually or as a script against real accounts:
  - Does a recurring task keep its recurrence after a date update that includes the recurrence string?
  - Does incremental sync report completed and deleted tasks?
  - Is Inbox never excluded?

  The results are recorded, and the fakes are adjusted to match how the real APIs behave.
- **Prior art:** none; the repo is empty. The first tests set the pattern: pytest, run with `uv`.

## Out of Scope

- Automatic deployment (CI deploys to the VPS on push). This is on the roadmap.
- Webhooks or Google push notifications for faster propagation. This is on the roadmap.
- Special handling for travel or time-zone changes beyond the Todoist account's time zone.
- Syncing undated tasks, or showing more than the next occurrence of a recurring task.
- Reading event descriptions back into Todoist.
- Syncing completed events older than the history window, or deleting old events.
- Multiple calendars, multiple Todoist accounts, or OAuth user auth.
- Creating the calendar automatically. The user creates it and shares it with the service account.
- No-code, Apps Script, serverless or GitHub Actions hosting (rejected; see docs/Spec.md).

## Further Notes

- **Verify these risks early, ideally as the first tickets:**
  - Rescheduling a recurring task from the calendar. Send the new date plus the original recurrence `string` and `lang`, then confirm `is_recurring` is still true.
  - Confirm that Todoist incremental sync reports `checked` and `is_deleted`.
  - Inbox must not be excluded. Treat it as a config validation error, or refuse to exclude it, so that tasks created from the calendar don't immediately lose their events.
- Don't pick a green color for the "Todoist" calendar, or open and completed events will look the same.
- Rollout:
  1. Disconnect the native Todoist Google Calendar integration and delete its calendar.
  2. Create the "Todoist" calendar and share it with the service account ("Make changes to events").
  3. Deploy in dry-run and review the logs.
  4. Switch to live.
- No `GLOSSARY.md` exists yet. These terms are used consistently here and are worth recording: **history copy**, **exclude list**, **leaving the filter**, **echo suppression**, **history window**.
