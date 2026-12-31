# Changelog

All notable changes are listed here, newest first. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [semantic versioning](https://semver.org/). Changes you have to make to `config.yaml` or `.env` when updating are marked as **Operator action**.

## [Unreleased]

## [0.1.1]

### Fixed

- The sync no longer stops for good with `item_update was rejected: ... ITEM_NOT_FOUND` after you delete the event of a task that is already gone from Todoist. Updating unblocks a sync that is stuck on this, with nothing to do on your side.
- Deleting a task in Todoist now also deletes its event when the deletion falls right before a full read (the first cycle, or after changing the rules or the account's time zone). Before, the event stayed in the calendar.
- Deleting a Todoist project now deletes the events of its synced tasks. Archiving a project keeps them.

## [0.1.0]

The first public version.

### Added

- Two-way sync between dated Todoist tasks and a dedicated Google Calendar, run as a Docker Compose service with a configurable interval.
- An optional healthchecks.io ping after each successful cycle (`HEALTHCHECKS_PING_URL`), so you get an email if the sync stops.
- Dry-run mode (`dry_run: true`, or `python -m todoist_gcal_sync.dry_run`) that logs the planned writes without making them.
- Exclusion of whole projects (with their sub-projects) and of tasks carrying a label (`@nocal` by default).
- Completed tasks keep their event, marked with a configurable prefix (default `✓`) and the completed color (default Basil), for a history window (30 days by default). After that the task remains unsynced in the calendar. Completed occurrences of recurring tasks leave a history copy at the old date.
- Calendar edits flow back to Todoist: moving, resizing, renaming, setting the completed color, deleting and creating events.
- Conflict resolution: when a task and its event both change between two cycles, the most recent change wins.
- Recovery from an expired sync token (410) and from lost state, without duplicating events.
- The service logs its version at startup (`starting v0.1.0: every …`), and a one-shot dry run logs it once before planning.

[Unreleased]: https://github.com/QuiteChridi/todoist-gcal-sync/compare/v0.1.1...HEAD
[0.1.1]: https://github.com/QuiteChridi/todoist-gcal-sync/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/QuiteChridi/todoist-gcal-sync/releases/tag/v0.1.0
