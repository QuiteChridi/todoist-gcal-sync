# todoist-gcal-sync

This is a self-hosted two-way sync between Todoist and a Google Calendar.
It runs as a Docker Compose service that runs a sync cycle, waits a configurable amout of time and repeats. It pings healthchecks.io after each successful cycle, so you get an email if the sync stops.

I mainly developed the tool for myself because I was annoyed with todoists builtin sync lacking capabilities. After using it without any issues for a few weeks, I figured I might share it with likeminded people.

### This tool might be right for you if...
- ... you don't want to pay.
- ... you don't want to share your todoits/gcal data with a third-party company.
- ... you are open to hosting something yourself.
- ... you prefer open source software.
- ... Todoists builtin sync lacks features.
- ... you prefer coding a feature up yourself than working arround it (feel free to contribute to the project in this case).

### This tool might **not** be right for you if...
- ... you don't have a (home) server.
- ... you'd rather pay for something that works out of the box than doing a bit of setup.
- ... you want software backed by a big team of developers.
- ... you don't want to have a separate calendar for your tasks
- ... you need a calendar other than google calendar

## How is it different from the builtin sync in todoist?

- Projects and individual tasks can be excluded.
- Completed tasks can be colored in the calendar instead of only adding a ✓ prefix (works 2-ways, so it's easy to complete a task from the calendar).
- Completed occurrences of recurring tasks stay visible as history copies.
- It does not sync your normal calendar events to the todoist calendar view, only the tasks in a dedicated calendar. 
- You need to host it yourself.

# Features
## What the tool does
- Dated tasks become events in a dedicated "Todoist" calendar: tasks with a
  time become timed events (using the task's duration, or a configurable
  default), tasks with only a date become all-day events.
- Changes to a task's title, date, time or duration update its event. Deleting
  a task or removing its date deletes the event.
- Completed tasks are colored with a `✓ ` title prefix and stay visible
  for a configurable history window (30 days by default).
- Recurring tasks show only their next occurrence. Completing one leaves a green
  ✓ history copy at the old date and moves the event to the next occurrence.
- Calendar changes flow back to Todoist:
  - Moving or resizing an event updates the task's due date and duration.
  - Switching between all-day and timed updates the task accordingly.
  - Renaming an event renames the task.
  - Setting the color to Basil completes the task; changing it back reopens it.
  - Deleting an event removes the task's due date but keeps the task.
  - Creating an event creates an Inbox task.
- Projects (with their sub-projects) and tasks with a label (`@nocal` by
  default) can be excluded.
- Event descriptions show the task's description, project, labels, parent task
  and a link to the task in Todoist.
- Synced events have no notifications, so Todoist and Calendar don't both
  remind you.
- When both sides changed, the most recent change wins.
- You need to host it yourself, and no third party gets access to your Todoist or Google account.

## What the tool (currently) does not
- Show all occurences of recurring tasks.
- Read calendar event descriptions back into Todoist. Edits to them are overwritten if the task changes.
- Sync multiple calendars (i.e. on a per-project basis) or multiple Todoist accounts.
- Delete completed tasks in the calendar
- Push changes instantly. Changes show up on the next cycle (every minute in the example config, you are free to decrease that).
- Distinguish between your and others tasks in shared projects

## Setup (updated 07.11.2026)

The setup involves creating a Google service account, a dedicated "Todoist"
calendar shared with that account, an optional healthchecks.io check for
uptime alerts, and two config files (`.env` and `config.yaml`). The last
steps start the sync, optionally first in dry-run, and then live.

### 1. Clone the repo

On the machine that will run the sync, which needs Docker with Docker Compose:

```sh
git clone https://github.com/QuiteChridi/todoist-gcal-sync.git
cd todoist-gcal-sync
cp .env.example .env
cp config.example.yaml config.yaml
```

All later commands run from this folder.

### 2. Todoist API token
In Todoist, open **Settings → Integrations → Developer** and copy the API
token to `TODOIST_API_TOKEN` in `.env`.

### 3. Google service account
1. In the [Google Cloud console](https://console.cloud.google.com/), create a
   project (or pick one) and enable the **Google Calendar API**.
2. Under **IAM & Admin → Service accounts**, create a service account. It needs no project roles.
3. On the service account's **Keys** tab, add a JSON key. Save it as
   `secrets/service-account.json` in this repo. `secrets/` is gitignored.
4. Note the service account's email (`…@….iam.gserviceaccount.com`) for the next step.

### 4. The "Todoist" calendar
1. In Google Calendar, create a new calendar. 
3. Under the calendar's **Settings and sharing → Share with specific people**,
   add the service account's email with **Make changes to events**.
4. Under **Integrate calendar**, copy the **Calendar ID**
   (`…@group.calendar.google.com`) to `GOOGLE_CALENDAR_ID` in `.env`.

### 5. healthchecks.io (optional)
Create a check on [healthchecks.io](https://healthchecks.io/) with a period
equal to `interval_minutes` in your `config.yaml` and a grace time
of about 10 minutes, so a single slow or failed cycle doesn't alert. Copy its ping URL to `HEALTHCHECKS_PING_URL` in `.env`.

### 6. config.yaml
Adjust your `config.yaml` to you liking. 

### 7. Disconnect the native integration
In Todoist → Settings →
Integrations → Google Calendar, disconnect it. Then delete the calendar it
created in Google Calendar (if you just want to try the tool disabeling the calendar is enough as well).

### 8. Look at what will be synced first (optional)
With `dry_run: true` in `config.yaml`:

```sh
docker compose up -d --build
docker compose logs -f
```

Each cycle logs a `dry run: would …` line for every write it would make and
writes nothing. Sync tokens aren't advanced in dry-run, so every cycle logs
the same plan. Check that it matches what you expect.

To check the plan once without Docker, run a single dry-run cycle locally:

```sh
uv run python -m todoist_gcal_sync.dry_run --config config.yaml --env .env
```

### 9. Switch to live
If you performed a dry-run, set `dry_run: false` in `config.yaml` and restart:

```sh
docker compose up -d --force-recreate
```

Otherwise just run:
```sh
docker compose up -d --build
```

`config.yaml` is read once at startup, so every config change needs a
restart. The first live cycle carries out the plan the dry-run showed.

## Deploying updates

```sh
git pull && docker compose up -d --build
```

The SQLite state (the task↔event mapping, snapshots and sync tokens) lives on
the `state` named volume, mounted at `/data`. It survives rebuilds and
restarts. `docker compose down` keeps it as well; only `docker compose down -v`
deletes it.

## Operations

- **Logs:** `docker compose logs -f`. A failed cycle logs `cycle failed` with
  the traceback, sends no ping, and the next cycle runs as usual. Each cycle
  only records what it has confirmed, so retrying is safe.
- **Alerts:** if no cycle succeeds within the period plus grace time,
  healthchecks.io emails you, and emails again when the sync recovers.
- **Restarts:** the service has `restart: unless-stopped`, so it comes back
  after a crash or a reboot.

## Troubleshooting

### The service can't read the service-account key

The service exits at startup with
`PermissionError: [Errno 13] Permission denied: '/run/secrets/google-service-account.json'`.

The container runs as uid 1000 and reads the key through a bind mount, so the
file must be readable by uid 1000. If your user on the host is uid 1000
(`id -u`), the default permissions are fine. Otherwise, hand the file to
uid 1000 and keep it private:

```sh
sudo chown 1000 secrets/service-account.json && chmod 600 secrets/service-account.json
```
