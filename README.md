# todoist-gcal-sync

A self-hosted two-way sync between Todoist and a dedicated Google Calendar
called "Todoist". It runs as a Docker Compose service that runs a sync cycle,
waits `interval_minutes` (1 minute in the example config) and repeats. It
pings healthchecks.io after each successful cycle, so you get an email if the
sync stops.

## Setup

### 1. Google service account

1. In the [Google Cloud console](https://console.cloud.google.com/), create a
   project (or pick one) and enable the **Google Calendar API**.
2. Under **IAM & Admin → Service accounts**, create a service account. It needs
   no project roles.
3. On the service account's **Keys** tab, add a JSON key. Save it as
   `secrets/service-account.json` in this repo. `secrets/` is gitignored.
4. Note the service account's email (`…@….iam.gserviceaccount.com`).

The container runs as uid 1000 and reads the key through a bind mount, so the
file must be readable by uid 1000. If your user on the host is uid 1000
(`id -u`), the default permissions are fine. Otherwise, hand the file to
uid 1000 and keep it private:

```sh
sudo chown 1000 secrets/service-account.json && chmod 600 secrets/service-account.json
```

### 2. The "Todoist" calendar

1. In Google Calendar, create a new calendar named **Todoist**.
2. Give it a color that is **not green**. Completed tasks are shown in Basil
   (green), so a green calendar would make open and completed tasks look the
   same.
3. Under the calendar's **Settings and sharing → Share with specific people**,
   add the service account's email with **Make changes to events**.
4. Under **Integrate calendar**, copy the **Calendar ID**
   (`…@group.calendar.google.com`).

### 3. healthchecks.io

Create a check on [healthchecks.io](https://healthchecks.io/) with a period
equal to `interval_minutes` (1 minute in the example config) and a grace time
of about 10 minutes, so a single slow or failed cycle doesn't alert. Copy its ping URL.

### 4. `.env` and `config.yaml`

```sh
cp .env.example .env
cp config.example.yaml config.yaml
```

Fill in `.env`:

- `TODOIST_API_TOKEN`: Todoist → Settings → Integrations → Developer.
- `HEALTHCHECKS_PING_URL`: the check's ping URL.
- `GOOGLE_CALENDAR_ID`: the Calendar ID from step 2.
- `GOOGLE_SERVICE_ACCOUNT_KEY_FILE`: only used for local runs. Docker Compose
  mounts `secrets/service-account.json` and overrides it.

In `config.yaml`, keep `dry_run: true` for now. Both files are gitignored.

`.env`, `config.yaml` and `secrets/service-account.json` must all exist before
`docker compose up`. A missing `.env` stops Compose; a missing `config.yaml` or
key makes Docker create an empty directory in its place, and the service then
fails at startup reading it. Delete that directory and create the file.

## Rollout

Do these steps in order. Running the native integration and this sync at the
same time would put every task in your calendars twice.

1. **Disconnect the native integration.** In Todoist → Settings →
   Integrations → Google Calendar, disconnect it. Then delete the calendar it
   created in Google Calendar.
2. **Create and share the "Todoist" calendar** (Setup, step 2).
3. **Deploy in dry-run.** With `dry_run: true` in `config.yaml`:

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

4. **Switch to live.** Set `dry_run: false` in `config.yaml` and restart:

   ```sh
   docker compose up -d --force-recreate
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

## Development

```sh
uv sync
uv run pytest
uv run pyright
```

Tests use in-memory fakes and recorded payloads and make no network calls.
