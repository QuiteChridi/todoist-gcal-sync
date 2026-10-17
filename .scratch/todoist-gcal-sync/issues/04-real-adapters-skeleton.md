# 04: Real Todoist and Google adapters for the skeleton path

**What to build:** Real adapters behind the Todoist and Calendar ports, covering what the skeleton uses: incremental Todoist `/sync` with `sync_token`, and Google `events.list` with `syncToken` plus `events.insert`, authenticated with a service account key file. A one-off command runs a single cycle against my real accounts in dry-run and prints the plan.

**Blocked by:** 03

**Status:** ready-for-agent

- [ ] Adapters translate API payloads to and from the port's domain types only, with no sync logic
- [ ] Adapter tests use recorded or hand-written payloads (fixtures from ticket 01 where available) and make no network calls
- [ ] Google 410 Gone is surfaced as a distinct "token expired" result
- [ ] Secrets: Todoist token from `.env`, service-account key from a file path. Neither is committed (`.gitignore` covers them)
- [ ] A dry-run single cycle against real accounts prints the planned writes
