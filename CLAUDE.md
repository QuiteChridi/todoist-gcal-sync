## Agent skills

### Issue tracker

Issues live in GitHub Issues (`QuiteChridi/todoist-gcal-sync`), managed with the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Default canonical labels (needs-triage, needs-info, ready-for-agent, ready-for-human, wontfix). See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one `GLOSSARY.md` + `docs/adr/` at the repo root. See `docs/agents/domain.md`.

### Config options

When changing an option in `config.example.yaml` affects existing events or tasks, its comment says how, and when starting over with a fresh calendar and state is safer.

### Releasing

Versioning rules and release steps: `docs/releasing.md`. Add each user-facing change to `Unreleased` in `CHANGELOG.md`, marking `config.yaml` or `.env` changes as **Operator action**.
