# Time zone override

The sync always uses the Todoist account's time zone. There is no option in `config.yaml` to choose a different one.

## Why this is out of scope

The time zone only matters for floating times (see `GLOSSARY.md`), and it works in both directions. Todoist → calendar, a floating "9:00" becomes 9:00 in that zone. Calendar → Todoist, an event dragged to 10:00 is written back as a floating "10:00" in the same zone. Todoist's own apps show floating times in the account's zone. An override that differs from it would make the two sides disagree: a task moved to 9:00 in the calendar would show at another hour in the Todoist app.

The reasons given for an override are covered better elsewhere:

- **The account's zone is wrong.** Fix it in Todoist's settings, and every Todoist app agrees with the sync again.
- **Travelling.** Todoist can update the account's zone automatically. Floating tasks are meant to move with the user, and the sync follows a change of the account's zone on its next cycle and moves the existing events (#9).

Due times with a time zone chosen for the task (fixed times) are exact moments and don't depend on any zone setting.

## Prior requests

- #9: "Config options for time zone and log level, and one --env default" (the time zone part)
