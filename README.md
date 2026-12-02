<div align="center">

# todoist-gcal-sync

**Self-hosted, two-way sync between Todoist and Google Calendar.**

![Python 3.14+](https://img.shields.io/badge/python-3.14%2B-3776AB?logo=python&logoColor=white)
![Docker Compose](https://img.shields.io/badge/runs%20on-Docker%20Compose-2496ED?logo=docker&logoColor=white)
![Self-hosted](https://img.shields.io/badge/self--hosted-no%20third%20parties-success)

</div>

---

## Contents

- [Overview](#overview)
- [Is it right for you?](#is-it-right-for-you)
- [Compared to the built-in integration](#compared-to-the-built-in-integration)
- [Features](#features)
  - [Todoist → Calendar](#todoist--calendar)
  - [Calendar → Todoist](#calendar--todoist)
  - [General](#general)
  - [Current limitations](#current-limitations)
- [Setup](#setup)
  - [1. Download the release files](#1-download-the-release-files)
  - [2. Get your Todoist API token](#2-get-your-todoist-api-token)
  - [3. Create a Google service account](#3-create-a-google-service-account)
  - [4. Create the "Todoist" calendar](#4-create-the-todoist-calendar)
  - [5. Set up healthchecks.io (optional)](#5-set-up-healthchecksio-optional)
  - [6. Adjust `config.yaml`](#6-adjust-configyaml)
  - [7. Disconnect the built-in integration](#7-disconnect-the-built-in-integration)
  - [8. Preview the sync (optional)](#8-preview-the-sync-optional)
  - [9. Go live](#9-go-live)
- [Configuration](#configuration)
- [Updating](#updating)
- [Starting over](#starting-over)
- [Operations](#operations)
- [Troubleshooting](#troubleshooting)
- [Contributing](#contributing)

## Overview

todoist-gcal-sync keeps your dated Todoist tasks and a dedicated Google Calendar in sync, in both directions. It runs as a Docker Compose service: it performs a sync cycle, waits a configurable interval, and repeats. After each successful cycle it can ping [healthchecks.io](https://healthchecks.io/), so you get an email if the sync stops.

I mainly built it for myself because Todoist's built-in Google Calendar integration lacked features I needed. After running it without issues for several weeks, I decided to share it with anyone who faces the same problems.

> [!WARNING]
> The code is provided as is. It can edit and delete your Todoist tasks. It cannot access or modify your other Google calendars, only the dedicated calendar you share with it.

## Is it right for you?

**✅ A good fit if you:**

- want a free solution
- don't want to share your Todoist or Google data with a third party
- are comfortable hosting a service yourself
- prefer open source software
- miss features in Todoist's built-in sync
- would rather build a missing feature than work around it ([contributions welcome](#contributing))

**❌ Probably not for you if you:**

- don't have a (home) server
- prefer paying for something that works out of the box
- want software backed by a large team
- don't want to use a separate calendar for your tasks
- use a calendar other than Google Calendar

## Compared to the built-in integration

| | todoist-gcal-sync | Todoist built-in |
| --- | :---: | :---: |
| Exclude projects and individual tasks | ✅ | ❌ |
| Mark completed tasks with an event color (two-way, so you can complete tasks from the calendar) | ✅ | ❌ (`✓` only) |
| Keep completed occurrences of recurring tasks as history | ✅ | ❌ |
| Sync your regular calendar events to Todoist | ❌ | ✅ |
| Hosting | Self-hosted | Managed |

## Features

### Todoist → Calendar

| In Todoist you... | In Google Calendar this... |
| --- | --- |
| add a date and time to a task | creates a timed event in the dedicated calendar (using the task's duration, or a configurable default) |
| add only a date to a task | creates an all-day event |
| change a task's title, date, time or duration | updates its event |
| delete a task or remove its date | deletes its event |
| complete a task | gives the event the completed color and title prefix (**Basil** and `✓` by default, both configurable), and keeps it visible for a configurable history window (30 days by default) |
| complete an occurrence of a recurring task | leaves a history copy in the completed color and with the prefix at the old date, and moves the event to the next occurrence |
| add a description, project, labels or a parent task | shows them in the event description, with a link back to Todoist |

### Calendar → Todoist

| In Google Calendar you... | In Todoist this... |
| --- | --- |
| move or resize an event | updates the task's due date and duration |
| switch between all-day and timed | updates the task accordingly |
| rename an event | renames the task |
| set the color to the completed color (**Basil** by default) | completes the task (changing it back reopens it) |
| delete an event | removes the task's due date, but keeps the task |
| create a new event | creates a task in your Inbox, or in a configured project (can be turned off) |

### General

| Feature | Details |
| --- | --- |
| Exclusions | Skip whole projects (including their sub-projects) or individual tasks carrying a label (`@nocal` by default). |
| Edits on both sides | If you change a task in Todoist and its event in Google Calendar between two syncs, your most recent change wins. |
| No duplicate reminders | Synced events have no notifications by default, so Todoist and Google Calendar don't both remind you. Open events can use the calendar's default reminders instead. |
| Safe Retries | Each cycle only records what it has confirmed, so a failed cycle is retried on the next run. |
| Time zone | Times without a time zone of their own are placed in your Todoist account's time zone, as the Todoist apps show them. When it changes, the next cycle moves their events, so a 9:00 task stays at 9:00. While travelling, turn on automatic time zone in Todoist's settings. Tasks with a time zone chosen for them, and history copies, keep their time. |

### Current limitations

| Limitation | Details |
| --- | --- |
| Recurring tasks | Only the next occurrence is shown, not all of them. |
| Event descriptions | Not synced back to Todoist. Edits to them are overwritten when the task changes. |
| Accounts and calendars | One calendar and one Todoist account only (no per-project calendars). |
| Completed tasks | Not deleted from the calendar; they stay for the history window. |
| Sync delay | Changes are not pushed instantly. They appear on the next cycle (every minute in the example config). |
| Shared projects | Your tasks and other people's tasks are not distinguished. |

## Setup

> Last updated: 2026-11-29

**Requirements:** a machine with Docker and Docker Compose, a Todoist account and a Google account.

Setup consists of creating a Google service account, a dedicated calendar shared with that account, an optional healthchecks.io check, and two config files (`.env` and `config.yaml`). Finally you start the sync, optionally in dry-run mode first.

### 1. Download the release files

On the machine that will run the sync, download the latest release's files into a new folder:

```sh
mkdir -p todoist-gcal-sync/secrets && cd todoist-gcal-sync
base=https://github.com/QuiteChridi/todoist-gcal-sync/releases/latest/download
curl -fsSL -o compose.yaml "$base/compose.yaml"
curl -fsSL -o .env "$base/env.example"
curl -fsSL -o config.yaml "$base/config.example.yaml"
```

All following commands run from this folder. `docker compose` pulls the published image, `ghcr.io/quitechridi/todoist-gcal-sync`, for `linux/amd64` and `linux/arm64`.

<details>
<summary>Build the image yourself instead</summary>

<br>

Clone the repository and copy the example files:

```sh
git clone https://github.com/QuiteChridi/todoist-gcal-sync.git
cd todoist-gcal-sync
cp .env.example .env
cp config.example.yaml config.yaml
```

Wherever this guide runs `docker compose up -d`, run `docker compose up -d --build` to build the image from the source. Without `--build`, Compose uses the published image. To update, run `git pull && docker compose up -d --build`.

</details>

### 2. Get your Todoist API token

In Todoist, open **Settings → Integrations → Developer** and copy the API token to `TODOIST_API_TOKEN` in `.env`.

### 3. Create a Google service account

1. In the [Google Cloud console](https://console.cloud.google.com/), create or select a project and enable the **Google Calendar API**.
2. Under **IAM & Admin → Service accounts**, create a service account. It needs no project roles.
3. On the service account's **Keys** tab, add a JSON key and save it as `secrets/service-account.json` in this folder. In a clone, the `secrets/` folder is gitignored.
4. Note the service account's email address (`…@….iam.gserviceaccount.com`) for the next step.

### 4. Create the "Todoist" calendar

1. In Google Calendar, create a new calendar.
2. Under the calendar's **Settings and sharing → Share with specific people**, add the service account's email with the permission **Make changes to events**.
3. Under **Integrate calendar**, copy the **Calendar ID** (`…@group.calendar.google.com`) to `GOOGLE_CALENDAR_ID` in `.env`.
4. Don't give the calendar your completed color (`completed_color`, **Basil** by default), or open tasks will look completed.

### 5. Set up healthchecks.io (optional)

Create a check on [healthchecks.io](https://healthchecks.io/) with a period equal to `interval_minutes` in `config.yaml` and a grace time of about 10 minutes, so a single slow or failed cycle doesn't trigger an alert. Copy its ping URL to `HEALTHCHECKS_PING_URL` in `.env`. Leave it empty to run without uptime alerts.

### 6. Adjust `config.yaml`

Tune the sync to your liking. See [Configuration](#configuration) for all options.

### 7. Disconnect the built-in integration

In Todoist, open **Settings → Integrations → Google Calendar** and disconnect it. Then delete the calendar it created in Google Calendar. If you only want to try the tool, hiding that calendar is enough.

### 8. Preview the sync (optional)

With `dry_run: true` in `config.yaml`, start the service and follow its logs:

```sh
docker compose up -d
docker compose logs -f
```

Each cycle logs a `dry run: would …` line for every write it would make, and writes nothing. Sync tokens are not advanced in dry-run mode, so every cycle logs the same plan. Check that it matches your expectations.

To check the plan once without Docker, run a single dry-run cycle from a clone with [uv](https://docs.astral.sh/uv/):

```sh
uv run python -m todoist_gcal_sync.dry_run
```

### 9. Go live

If you did a dry run, set `dry_run: false` in `config.yaml` and recreate the container:

```sh
docker compose up -d --force-recreate
```

Otherwise, start the service directly:

```sh
docker compose up -d
```

The first live cycle carries out the plan the dry run showed.

## Configuration

Secrets and account details live in `.env`, sync behavior in `config.yaml`. Both files are gitignored.

**`.env`**

| Variable | Description |
| --- | --- |
| `TODOIST_API_TOKEN` | Your Todoist API token. |
| `GOOGLE_CALENDAR_ID` | ID of the dedicated calendar shared with the service account. |
| `HEALTHCHECKS_PING_URL` | Optional healthchecks.io ping URL. Leave empty to disable. |

**Service-account key**

Docker Compose mounts `secrets/service-account.json` into the container. Local runs read the same file relative to the working directory. To use a key stored elsewhere, pass `--key-file PATH` to `todoist_gcal_sync.runner` or `todoist_gcal_sync.dry_run`.

**`config.yaml`**

| Key | Default | Description |
| --- | --- | --- |
| `default_duration_minutes` | `60` | Event length for timed tasks without a duration. |
| `interval_minutes` | `1` | Minutes to wait between sync cycles. |
| `dry_run` | `true` | Log planned writes without making them. |
| `exclude_projects` | `[]` | Project names (exact, case-sensitive) whose tasks and sub-projects are not synced. Inbox can't be excluded. |
| `exclude_label` | `nocal` | Tasks with this label are never synced. |
| `history_window_days` | `30` | Days after completion that a task's event is still kept in sync (max 90, Todoist's history limit). |
| `completed_color` | `basil` | Event color of completed tasks: `lavender`, `sage`, `grape`, `flamingo`, `banana`, `tangerine`, `peacock`, `graphite`, `blueberry`, `basil` or `tomato`. Giving an open event this color completes its task. |
| `completed_prefix` | `✓` | Put in front of completed tasks' event titles; `""` for none. |
| `new_task_project` | `Inbox` | Project that tasks created from calendar events go into: `Inbox`, or another project name (exact, case-sensitive). It must name exactly one project, outside the excluded ones; otherwise every cycle fails. |
| `create_tasks_from_events` | `true` | Whether an event you create in the calendar becomes a task. With `false`, such events are left alone. |
| `event_reminders` | `none` | `none` for no reminders, or `default` for the calendar's default reminders on open events. Completed events and history copies never have reminders. |
| `log_level` | `info` | The least severe log lines shown: `debug`, `info`, `warning` or `error`. `debug` adds how each cycle read both sides and what it decided for each changed task and event. |

`config.yaml` is read once at startup, so every change requires a restart (`docker compose up -d --force-recreate`). After a change of `completed_color` or `completed_prefix`, the next cycle repaints the completed events and history copies within the history window, without reopening any task. See [`config.example.yaml`](config.example.yaml) for what changing each option does to existing events and tasks, and for details such as quoting project names.

The event description's wording is fixed English text and not configurable: the `Project:`, `Labels:` and `Parent:` lines, and the title `(No title)` that a task created from an untitled event gets.

## Updating

Check [`CHANGELOG.md`](CHANGELOG.md) or the [release notes](https://github.com/QuiteChridi/todoist-gcal-sync/releases) for **Operator action** in `config.yaml` or `.env`, then:

```sh
docker compose pull && docker compose up -d
```

`compose.yaml` follows `latest`. To update manually, pin `:X.Y.Z` (or `:X.Y` for patch updates only) in its `image:` line. The service logs its version at startup (`starting v…`).

The SQLite state (task ↔ event mapping, snapshots and sync tokens) lives on the `state` named volume, mounted at `/data`. It survives updates, rebuilds, restarts and `docker compose down`. Only `docker compose down -v` deletes it.

## Starting over

The state is tied to one calendar and one Todoist account. To switch either, start with a fresh state:

1. Set the new `GOOGLE_CALENDAR_ID` (see [Setup › 4](#4-create-the-todoist-calendar)) or `TODOIST_API_TOKEN` (see [Setup › 2](#2-get-your-todoist-api-token)).
2. Delete the state: `docker compose down -v`.
3. Continue with [Setup › 8](#8-preview-the-sync-optional).

Existing history copies are not recreated. The old calendar keeps its now-unsynced events.

## Operations

- **Logs:** `docker compose logs -f`. For more detail, set `log_level: debug`. A failed cycle logs `cycle failed` with the traceback and sends no ping; the next cycle runs as usual.
- **Refusals:** a cycle writes nothing and logs `cycle refused:` with what to do when the state belongs to another calendar or Todoist account, or when the calendar suddenly lacks the events of most synced tasks (which would remove their due dates).
- **Alerts:** if no cycle succeeds within the period plus grace time, healthchecks.io emails you, and emails again once the sync recovers.
- **Restarts:** the service uses `restart: unless-stopped`, so it comes back after a crash or reboot.

## Troubleshooting

<details>
<summary><strong>The service can't read the service-account key</strong></summary>

<br>

The service exits at startup with:

```
PermissionError: [Errno 13] Permission denied: '/run/secrets/google-service-account.json'
```

The container runs as uid 1000 and reads the key through a bind mount, so the file must be readable by uid 1000. If your host user is uid 1000 (check with `id -u`), the default permissions are fine. Otherwise, hand the file to uid 1000 and keep it private:

```sh
sudo chown 1000 secrets/service-account.json && chmod 600 secrets/service-account.json
```

</details>

## Contributing

Issues and pull requests are welcome. [Open an issue](https://github.com/QuiteChridi/todoist-gcal-sync/issues/new/choose) with the bug report or feature request form. If a feature is missing, feel free to build it.

Report security problems privately as described in [`SECURITY.md`](SECURITY.md), not in an issue.

To work on the code, install [uv](https://docs.astral.sh/uv/), then run the linter, the formatter check, the type checker and the tests. CI runs the same checks on every push to `main`, every pull request and before every release:

```sh
uv sync
uv run ruff check
uv run ruff format --check
uv run pyright
uv run pytest
```

`uv run ruff check --fix` and `uv run ruff format` fix most findings.
