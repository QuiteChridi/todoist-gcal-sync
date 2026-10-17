# 04: Real Todoist and Google adapters for the skeleton path

**What to build:** Real adapters behind the Todoist and Calendar ports, covering what the skeleton uses: incremental Todoist `/sync` with `sync_token`, and Google `events.list` with `syncToken` plus `events.insert`, authenticated with a service account key file. A one-off command runs a single cycle against my real accounts in dry-run and prints the plan.

**Blocked by:** 03

**Status:** done

- [x] Adapters translate API payloads to and from the port's domain types only, with no sync logic
- [x] Adapter tests use recorded or hand-written payloads (fixtures from ticket 01 where available) and make no network calls
- [x] Google 410 Gone is surfaced as a distinct "token expired" result
- [x] Secrets: Todoist token from `.env`, service-account key from a file path. Neither is committed (`.gitignore` covers them)
- [x] A dry-run single cycle against real accounts prints the planned writes

## Comments

**2026-10-17 (agent):** Implemented.
- `src/todoist_gcal_sync/http.py`: a small `Transport` seam. `RequestsTransport` wraps a `requests.Session`, and `ApiError` is raised for unexpected statuses.
- `src/todoist_gcal_sync/todoist_api.py`: `TodoistAdapter.from_token(token)`. It calls incremental `/sync` with `resource_types=["items"]` (`*` when there is no token yet). Floating due times are read in the account's time zone, which is looked up once through `/sync` `["user"]` → `tz_info.timezone`. Times ending in `Z` stay UTC. Durations are converted to minutes. Date-only and undated tasks get `due_datetime=None`. Tombstones come through as tasks with no due date.
- `src/todoist_gcal_sync/google_calendar.py`: `GoogleCalendarAdapter.from_service_account_file(key, calendar_id)` with scope `calendar.events`. `events.list` sends `syncToken` on every page and takes `nextSyncToken` from the last page. `events.insert` sends the summary, start, end and `extendedProperties.private.todoistId`. **410 → `SyncTokenExpired()`**, a separate return value; the port now returns `EventChanges | SyncTokenExpired`.
- Tests: `tests/test_todoist_adapter.py` and `tests/test_google_calendar_adapter.py` use `tests/fake_transport.py`, with ticket 01's fixtures plus hand-written payloads. No network calls.
- Secrets: `load_secrets` in `config.py` reads `TODOIST_API_TOKEN` and `GOOGLE_SERVICE_ACCOUNT_KEY_FILE` from the environment first, then from the `.env` file. `.gitignore` covers `.env`, `secrets/`, `*service-account*.json` and any JSON file in the repo root, since Google names downloaded keys `<project>-<hash>.json`.

**Notes for later tickets (from the review):**
- The engine has a stopgap for 410: it re-lists with no token and keeps going. Without it the cycle has no way to continue. Ticket 15 replaces it with real reconciliation. The Seam 1 fake can now simulate a 410 with `FakeCalendar.expire_sync_tokens()`.
- The Calendar adapter leaves out **cancelled** and **all-day** events (`_representable`), because the domain can't represent them yet. Tickets 06 and 12 must extend `Event` and remove this filter. Ticket 12 needs the cancelled entries.
- The Todoist adapter ignores `checked` and `is_deleted`, because `Task` has no fields for them yet. Ticket 06 or 09 adds them. Per ticket 01, the engine must check `is_deleted` before applying any filter rule.
- The time-zone lookup was pulled forward from ticket 06 so that the dry-run plan shows correct times.

**Remaining (needs you):** this container has no credentials, so the real dry-run hasn't been run yet. To run it:
1. Put `TODOIST_API_TOKEN=...` and `GOOGLE_SERVICE_ACCOUNT_KEY_FILE=/path/to/key.json` in `~/.config/todoist-gcal-sync/.env`.
2. Share the "Todoist" calendar with the service account ("Make changes to events").
3. Create a `config.yaml` containing `calendar_id: <id>@group.calendar.google.com`.
4. Run `uv run python -m todoist_gcal_sync.dry_run --config config.yaml`.

It should log one `dry run: would insert event …` line per open timed task, and write nothing.

### 2026-10-17: real-account dry-run

Ran `uv run python -m todoist_gcal_sync.dry_run --config config.yaml` against the real accounts.
- Todoist authenticated, and the account time zone was looked up.
- The service account signed in to Google, and the calendar was found.
- The run logged 7 `dry run: would insert event …` lines, one per open timed task, and wrote nothing.
- The times carry `+01:00`, which is right: the account's time zone is `Europe/London` (BST).
- The first attempt failed with 404 because `config.yaml` had the wrong `calendar_id`.

Observation for ticket 07: some task titles are Markdown links (`[text](url)`). They would show up raw as event titles.
