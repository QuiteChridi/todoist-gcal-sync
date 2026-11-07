---
status: accepted
date: 2026-10-16
---

# A self-hosted service that polls both sides and diffs against snapshots

Todoist's native Google Calendar integration syncs every project, can't leave private or noisy projects out, only marks completed tasks with a ✓ prefix, and doesn't turn new calendar events into tasks. The paid tools we found either can't exclude projects, can't recolor completed tasks, or are closed source. So we run our own small Python service in a Docker Compose container on a VPS. Every couple of minutes it pulls incremental changes from both sides (the Todoist `sync_token` and the Google `syncToken`) and diffs each task and event against the last-synced snapshot kept in SQLite, which is how it tells user changes from its own echoes and spots conflicts.

## Considered Options

- **Todoist's native integration**: rejected for the reasons above; it is the thing this project replaces.
- **Webhooks or Google push notifications**: would propagate changes faster, but need an endpoint reachable from the internet. Polling every couple of minutes with sync tokens is fast enough, and a missed cycle is caught up by the next one. Push stays on the roadmap.
- **Apps Script, no-code tools, serverless functions or GitHub Actions on a schedule**: rejected in favor of a long-running container that restarts on its own, keeps its state in a SQLite file on a volume, and deploys with `git pull && docker compose up -d --build`.
