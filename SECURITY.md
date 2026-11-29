# Security policy

## Reporting a vulnerability

Report vulnerabilities through GitHub's private vulnerability reporting: open the repository's **Security** tab and click **Report a vulnerability**, or go straight to the [report form](https://github.com/QuiteChridi/todoist-gcal-sync/security/advisories/new).

Never report a vulnerability in a public issue, pull request or comment.

## Scope

- Anything that could expose or misuse the Todoist API token, the Google service-account key or the healthchecks.io ping URL
- Writes to Todoist or the calendar beyond what the sync's rules allow
- The published container image

## Verifying the image

Each published image carries a build provenance attestation, which shows it was built from this repository by its release workflow. Verify it with the [GitHub CLI](https://cli.github.com/):

```sh
gh attestation verify oci://ghcr.io/quitechridi/todoist-gcal-sync:latest --repo QuiteChridi/todoist-gcal-sync
```

## Supported versions

Only the latest release gets security fixes.

## What to expect

This is a project maintained in spare time. You'll get an acknowledgement of your report, then either a fix or an explanation of why no change is needed.
