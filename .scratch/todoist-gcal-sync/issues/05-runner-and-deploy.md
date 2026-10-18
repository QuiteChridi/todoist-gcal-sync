# 05: Runner, healthchecks.io and Docker Compose deploy

**What to build:** The long-running service. It loops at the configured interval (default 2 minutes) and runs a cycle each time. A successful cycle pings the healthchecks.io URL from `.env`; a failed cycle logs the error, skips the ping, and the loop keeps going. Packaged as a Docker image and a Docker Compose service with `restart: unless-stopped`, a volume for the SQLite state, and the service-account key mounted as a file. A README documents setup, deployment (`git pull && docker compose up -d --build`) and the rollout steps from the spec.

**Blocked by:** 04

**Status:** ready-for-human

- [x] Successful cycle → healthchecks.io pinged; failed cycle → error logged, no ping, the next cycle still runs
- [ ] `docker compose up -d --build` starts the service; state survives a container rebuild
- [x] README covers creating the "Todoist" calendar (non-green color), sharing it with the service account, `.env` and key setup, dry-run first, switching to live, and disconnecting the native integration
- [x] Runner behavior tested with a fake cycle and a fake pinger

## Comments

**2026-10-18 (agent):** Implemented.
- `src/todoist_gcal_sync/runner.py`: `run_forever(cycle, pinger, interval_seconds, sleep)` runs a cycle, pings on success, logs `cycle failed` with the traceback on failure (no ping), then waits the interval. A failed ping only logs a warning, so healthchecks.io being down doesn't look like a sync failure. `main()` is the service entry point (`python -m todoist_gcal_sync.runner --config … --env … --state …`) and refuses to start without `HEALTHCHECKS_PING_URL`. The wait comes *after* each cycle, so the real period is the interval plus the cycle time.
- `src/todoist_gcal_sync/healthchecks.py`: `HealthchecksPinger` sends a GET to the ping URL. Its errors (`PingFailed`) never contain the URL, so the check UUID stays out of the logs.
- Config: `interval_minutes` (default 2; the example config uses 1, per the user). Secrets: optional `HEALTHCHECKS_PING_URL`, so `dry_run` still works without it.
- Packaging: `Dockerfile` (python:3.14-slim + uv 0.13.1, non-root uid 1000, `/data` pre-created for the volume), `.dockerignore` (an allowlist, so no secrets/config/state reach the image), `compose.yaml` (`restart: unless-stopped`, `init: true` for SIGTERM, named `state` volume at `/data`, config and key bind-mounted read-only with `create_host_path: false`, log rotation), `.env.example`, `README.md`.
- Tests: `tests/test_runner.py` (fake cycle, fake pinger, fake sleep) and `tests/test_healthchecks.py` (fake transport).

**Remaining (needs you):** this container has no Docker, so `docker compose up -d --build` and "state survives a rebuild" are unverified (that box is unchecked). The image's `uv sync --locked --no-dev` steps were checked outside Docker against the files `.dockerignore` lets through. On the VPS, run `docker compose up -d --build`, then `docker compose up -d --build --force-recreate`, and check that the second start doesn't plan the first cycle's inserts again.

Not covered by tests: the new config paths (`interval_minutes` validation, `HEALTHCHECKS_PING_URL` loading); the config loader isn't an agreed seam. `runner.main` and `dry_run.main` duplicate the adapter wiring; worth extracting if a third entry point appears.
