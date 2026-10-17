# 05: Runner, healthchecks.io and Docker Compose deploy

**What to build:** The long-running service. It loops at the configured interval (default 2 minutes) and runs a cycle each time. A successful cycle pings the healthchecks.io URL from `.env`; a failed cycle logs the error, skips the ping, and the loop keeps going. Packaged as a Docker image and a Docker Compose service with `restart: unless-stopped`, a volume for the SQLite state, and the service-account key mounted as a file. A README documents setup, deployment (`git pull && docker compose up -d --build`) and the rollout steps from the spec.

**Blocked by:** 04

**Status:** ready-for-agent

- [ ] Successful cycle → healthchecks.io pinged; failed cycle → error logged, no ping, the next cycle still runs
- [ ] `docker compose up -d --build` starts the service; state survives a container rebuild
- [ ] README covers creating the "Todoist" calendar (non-green color), sharing it with the service account, `.env` and key setup, dry-run first, switching to live, and disconnecting the native integration
- [ ] Runner behavior tested with a fake cycle and a fake pinger
