# 06: Full lifecycle of open tasks, Todoist to Calendar

**What to build:** Every change to an open, dated task in Todoist is mirrored to the calendar. Date-only tasks become all-day events. Timed tasks use their duration, or 1h if they have none. Changes to the title, date, time or duration update the event. Removing the date or deleting the task deletes the event; adding a date to an undated task creates one. Times use the Todoist account's time zone. Sync tokens and snapshots only advance after the cycle's writes succeed, so a failed cycle is retried safely. The Todoist fake follows the incremental-sync behavior recorded in ticket 01, and the adapters are extended with the calls this ticket needs (patch and delete).

**Blocked by:** 01, 03

**Status:** done

- [x] Date-only → all-day; datetime → timed with duration, or the default from config (1h)
- [x] Title, date, time and duration changes update the event
- [x] Removing the date → event deleted; adding a date → event created; deleting the task → event deleted
- [x] Account time zone respected (tested with a non-UTC zone)
- [x] A write failure partway through a cycle → next cycle completes the work without duplicates
- [x] Adapter coverage for event patch and delete

## Comments

**2026-10-19 (agent):** Implemented.
- Domain: `Task.due_date` (date-only) next to `due_datetime`, and `Task.is_deleted` for tombstones. `Event.start`/`end` are dates for all-day events, with `end` exclusive.
- Engine: `_sync_task` inserts, patches or deletes the task's event. It compares the wanted event (title, start, end) with the stored snapshot of the last write, so a retried cycle repeats only what wasn't confirmed. `is_deleted` is checked before anything else. Event times are written in UTC: a duration is elapsed time across a daylight-saving change, and Python never finds an ambiguous zoned time (`fold=1`) equal to one in another zone, which would make every cycle patch again.
- Ports/adapters: `CalendarPort.patch_event` / `delete_event`. The Google adapter's PATCH sends the unused `date`/`dateTime` as null, so an event can switch between all-day and timed. DELETE treats 404 and 410 as already deleted. All-day events are now listed. The Todoist adapter reads date-only due dates and `is_deleted`.
- State: `synced_event(task_id)` reads the last-written event back; `forget_task` drops the mapping and snapshots after a delete.
- Fakes: `FakeTodoist.update_task` / `delete_task` (blanked tombstone, as in ticket 01); `FakeCalendar.patch_event` / `delete_event`; `failing_inserts` renamed to `failing_tasks` and applies to every write.

**Decided (user, 2026-10-19): handle calendar deletions now.** This pulls the first item of ticket 12 forward. The rule is the spec's: deleting an event in the calendar removes the task's due date and keeps the task. A date added later gives it a new event. When the task also changed in Todoist during the same cycle, the later change wins (event `updated` vs task `updated_at`; when Google doesn't say when the event was deleted, the cycle time is used, so the deletion wins). A task deleted in Todoist as well needs no writes. This also fixes the stuck PATCH: the deletion is applied before the task's change, so the engine never patches a deleted event.
- `CalendarPort.list_changes` reports cancelled events in `EventChanges.deleted` (`DeletedEvent`, incremental listings only). `TodoistPort.remove_due_date` sends an `item_update` with `due: null`, and a rejected command raises `CommandRejected`.
- Our own deletes come back as cancelled events with no mapping and are ignored. Our `remove_due_date` comes back as an undated task with no mapping and is a no-op.
- Still open: a deletion is missed if Google expires the sync token first (a full listing doesn't include deleted events). Rebuilding the mapping belongs to ticket 15. A PATCH can still race a deletion made between the listing and the write; the next cycle then sees the deletion.

Not covered, out of 06's scope: an insert that Google commits but whose response is lost still duplicates on retry (this was already true since ticket 03; a client-chosen event id would fix it). Patching an event that has `start.timeZone` (set when edited in the Google UI) to all-day is untested against the real API.

**2026-10-19 (agent):** Checked by the user against the real calendar with a local Docker run. Date-only tasks that existed before the upgrade were missed, because the old code had already advanced the Todoist token past them; clearing the Todoist token fixed it. The general fix (a full Todoist read when the sync rules or scope config change) is recorded in ticket 08.
