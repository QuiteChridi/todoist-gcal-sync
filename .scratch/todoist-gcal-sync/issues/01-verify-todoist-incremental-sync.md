# 01: Check whether Todoist incremental sync reports completed and deleted tasks

**What to build:** A short script, run against my real Todoist account, that records what incremental `/sync` (with a `sync_token`) returns after I complete a task, delete a task, remove a task's date, and complete one occurrence of a recurring task. Also check what `/tasks/completed/by_completion_date` and `/activities` return for the same actions. Write the findings below so the Todoist fake can be built to behave the same way.

**Blocked by:** None (can start immediately)

**Status:** resolved

- [x] Script exists and runs with the Todoist token from `.env`
- [x] Findings recorded under `## Comments`: is `checked` reported? is `is_deleted` reported? what changes for a recurring completion (is `checked` still false, does the due date advance, what does `/activities` show)?
- [x] Representative response payloads saved as fixtures for adapter tests (personal data removed)
- [x] Any deviation from docs/Spec.md's assumptions is called out

## Comments

### 2026-10-17: probe results

Ran `uv run python scripts/probe_todoist_sync.py` against the real account. The token comes from `TODOIST_API_TOKEN` in `~/.config/todoist-gcal-sync/.env`. It used a throwaway project, which the script deleted afterwards. The sanitized payloads are in `tests/fixtures/todoist/`: one `sync_NN_after_<action>.json` per step, plus `completed_by_completion_date.json` and `activities.json`.

**Incremental `/sync` (with `sync_token`, `resource_types=["items"]`)**

| Action | Reported? | `checked` | `is_deleted` | `due` | Other |
|---|---|---|---|---|---|
| Complete (`item_close`, non-recurring) | yes | `true` | `false` | kept (2026-10-18) | `completed_at` set, `completed_count` 0→1 |
| Delete (`item_delete`) | yes | `false` | `true` | `null` | tombstone, see below |
| Remove date (`item_update`, `due: null`) | yes | `false` | `false` | `null` | `updated_at` bumped, **`postponed_count` 0→1** |
| Complete one recurring occurrence (`item_close`) | yes | **`false`** | `false` | **advanced** 2026-10-17 → 2026-10-18, `is_recurring` stays `true` | `completed_at` stays `null`, **`completed_count` 0→1**, `updated_at` bumped |

- Yes, `checked` is reported for completions, and `is_deleted` for deletions.
- A completed task stays in incremental sync with its due date, so its event can stay at the same date and turn green.

**`/tasks/completed/by_completion_date`**: lists only the non-recurring completion. **Recurring occurrence completions don't appear here.** Deleted and undated tasks don't appear either, as expected. Caveat: this is one sample. The endpoint was queried about 1s after the recurring close, in the same retry pass that already showed every activity, so lag is unlikely but hasn't been ruled out.

**`/activities` (`object_type=item`)**: shows a `completed` event for both the plain and the recurring completion, plus `deleted` and `updated` events. Results come newest first and are paged with `next_cursor`. For a recurring completion, `extra_data` includes:
- `is_recurring: true`
- `completed_due_date` (UTC, `…T22:59:59Z`) and `completed_due_date_local` (`2026-10-17T23:59:59`): the occurrence that was completed. This is the date for the history copy.
- `due_date`: the next occurrence.
- For date-only tasks (`has_time: false`) the dates are end-of-day stamps. Only date-only tasks were probed, so the format for timed tasks is unverified.

**Differences from the spec's assumptions** (compared against `.scratch/todoist-gcal-sync/spec.md`; the `docs/Spec.md` the ticket mentions doesn't exist)

1. **Deletion tombstones are blanked out.** A deleted item comes back with `content: ""`, `due: null`, `added_at: 1970-01-01…`, `updated_at: null` and a dummy `project_id: "2222222222222222"`. That is Todoist's own output, not a leaked id: the real probe project id would have been replaced with `project-probe`. Only `id` and `is_deleted: true` can be relied on. The engine must check `is_deleted` before applying any filter rule (project exclusion, "no due date → leaving the filter"), and must not use the tombstone's other fields. The fake's deleted items should look like this too.
2. **"Fetch recently completed tasks" can't detect recurring completions.** `/tasks/completed/by_completion_date` leaves them out. Recurring completions have to come from `/activities` (`event_type=completed` with `extra_data.is_recurring`) or from incremental sync. The spec already lists both signals, so this only rules out the completed-tasks endpoint as a source for recurring completions.
3. **There's a simpler signal than "due date moved forward":** for a recurring task, `completed_count` goes up while `checked` stays `false`. This is reported straight in incremental sync, so no activity call is needed to notice it. The activity is still needed to get the exact date of the completed occurrence (`completed_due_date_local`), unless the snapshot's previous due date is used instead.
4. Removing a date shows up as an ordinary update with `due: null`, as the spec assumes ("leaving the filter"). Todoist counts it as a postponement (`postponed_count` 0→1), so `postponed_count` can't be used to tell moves apart from removals.

**What the Todoist fake should do (ticket 03 onward):** report `checked`/`completed_at` on close. On recurring close, keep `checked=false`, advance `due.date`, and increment `completed_count`. Report deletions as blanked tombstones. Leave recurring completions out of the completed-tasks query, and log `completed` activities that carry `completed_due_date_local` and `is_recurring`.
