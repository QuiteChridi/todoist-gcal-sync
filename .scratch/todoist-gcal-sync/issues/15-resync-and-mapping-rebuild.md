# 15: Recovery: 410 full resync and mapping rebuild

**What to build:** The sync recovers from losing its tokens or its state. When Google returns 410 Gone, the sync does a full resync of the calendar and reconciles it against the stored mapping, with no duplicate events or tasks. With an empty state store (lost volume), the mapping is rebuilt from each event's `todoistId` and history-copy marker, together with a full Todoist sync. Existing events are adopted rather than recreated.

**Blocked by:** 10, 12

**Status:** ready-for-agent

- [ ] 410 → full resync, no duplicates, sync continues incrementally afterwards
- [ ] Empty state store with populated calendar and Todoist → mapping rebuilt, zero creates, and history copies recognized as history copies
- [ ] Events without a `todoistId` found during a rebuild are treated as new calendar events (ticket 12's rule)

## Comments

**From 06a (2026-10-22):** `_join` in `engine.py` already takes `listing_complete`, but `run_cycle` always passes `False`. When this ticket turns it on:
- Pass `True` only for the full re-listing after `SyncTokenExpired`, never for an incremental listing.
- Check that the full listing has no time window; otherwise events outside it would count as deleted.
- A deletion inferred this way has `deleted_at=None`, so "later change wins" compares the task's change time with *now*. A task edited between the real deletion and the cycle would lose its date. A better estimate of when the event was deleted is the time of the last confirmed write (from the snapshot).
