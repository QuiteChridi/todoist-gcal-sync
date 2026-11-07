---
status: accepted
date: 2026-10-16
---

# Authenticate to Google with a service account, not OAuth

The sync signs in to Google with a service-account key, and the user shares the dedicated calendar with that account ("Make changes to events"). An OAuth user flow would need a consent screen and refresh tokens, which can expire and silently stop an unattended service. The cost is a manual setup step: the user creates the service account and shares the calendar with it, and the sync can only see calendars shared that way. Multiple calendars and OAuth user auth are out of scope.
