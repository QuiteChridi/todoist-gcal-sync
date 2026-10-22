# 06b: Dry run lives in one place

**What to build:** A refactor with no change in behavior. Every write the sync makes goes through one write module, and the sync rules no longer know whether the cycle is a dry run. The write module has two adapters. The live adapter performs the write, then records the confirmed result in the state store. The dry-run adapter logs the planned write and records nothing. The module owns every state store write, including store-only ones such as forgetting a mapping. A final commit step advances the sync tokens; it does nothing in dry run and isn't reached when a write fails, so a failed cycle is still retried in full. Today the six `config.dry_run` branches in `engine.py` repeat the logging and the "record only after confirm" step. Tickets 07–15 add about five more remote write kinds, and each would need both again.

**Blocked by:** 06a

**Status:** done

- [x] No `config.dry_run` checks are left in the sync rules; the write module and the commit step are the only places that branch on dry run
- [x] Every state store write (record after confirm, forget, sync tokens) goes through the write module
- [x] Intents are named after sync outcomes ("insert event for task", "remove due date because the event was deleted"), not port calls; each intent logs itself once, live or planned
- [x] Dry-run log lines keep the wording the existing tests look for (`insert event`, `patch event`, `delete event`, `remove the due date of task …`)
- [x] The `event_gone` / `events_gone` workaround is gone (06a removes the store reads in the middle of the cycle; 06b removes the dry-run reason for it)
- [x] Every existing test in `tests/test_sync_cycle.py` passes unchanged, including the four dry-run tests (`:72`, `:89`, `:333`, `:480`)
- [x] One growing dry-run scenario test: a world that triggers every write kind, run in dry run, the fakes unchanged, then switching to live carries out the same plan. Tickets from 09 on add their write kind to it instead of writing their own dry-run test.

## Decisions

Agreed with the user on 2026-10-22, from the architecture review (candidate B).

- **Seam:** one write module with a domain-level interface and two adapters (live, dry run). Rejected: dry-run adapters around `TodoistPort` / `CalendarPort`. They are shallow, the rules would still record to the store, so dry run would record made-up ids, and the log would lose the sync context ("for task t1, whose event was deleted").
- **Input:** the per-item outcome that 06a's reconciliation returns. 06b replaces 06a's stand-in applier with the write module.
- **Writes that depend on each other** become one composite intent, so dry run never has to make up results. Example for ticket 12: item_add, writing the new id back to the event's `todoistId`, and recording the mapping. Independent writes stay separate intents (a history copy plus moving the live event).
- **Store writes belong to the write module.** The rules read the store only through 06a's join, before any write.
- **Commit step:** called last by `run_cycle`. Live, it advances both tokens (and, once ticket 08 adds it, the scope fingerprint) in one transaction. Dry run makes it a no-op.
- **Todoist command batches (ticket 11):** one flush per sync item at first, so a rejected command never leaves another item's writes unrecorded. Revisit only if rate limits bite.
- **Tests:** stay at the `run_cycle` seam. No direct tests of the write module's adapters.

## Background

The inventory of today's branches, the write kinds tickets 07–15 add, and the reasoning behind each decision were drawn up during the review. The table of today's branches:

| `engine.py` | Write | Dry-run log |
|---|---|---|
| `:41-43` | advance sync tokens | none (silent return) |
| `:80-81` | forget the mapping, task keeps its date | none |
| `:84-88` | `remove_due_date`, then forget | `would remove the due date of task …` |
| `:108-112` | `delete_event`, then forget | `would delete event …` |
| `:117-120` | `insert_event`, then `record_synced` | `would insert event …` |
| `:123-128` | `patch_event`, then `record_synced` | `would patch event …` |

New write kinds coming: history-copy insert (10), `item_update` (11), `item_add` plus id write-back (12), `item_close` / `item_uncomplete` (13). Store-only: adopting an existing event (15), the scope fingerprint (08).

## Comments

**2026-10-22 (agent):** Implemented.
- `writes.py` is the write module. Each intent (`InsertEventForTask`, `PatchEventForTask`, `DeleteEventForTask`, `RemoveDueDateForDeletedEvent`, `KeepDateAfterEventDeleted`) describes itself and carries out its own remote write plus store record. `LiveWrites` carries the intent out and then logs it. `DryRunWrites` logs `dry run: would …` and records nothing. `writes_for(config, …)` picks the adapter, and `commit` advances the tokens, or does nothing in dry run.
- `engine.py` keeps only store reads (in the join). `_reconcile` returns intents, and `run_cycle` performs them and commits last.
- Behavior change, as the "logs itself once, live or planned" criterion asks: live cycles now log each write at INFO. The keep-date line now reads "keep the date of task …, which changed after its event … was deleted".
- The new scenario test is `test_dry_run_plans_every_write_kind_and_going_live_carries_out_the_plan`. Tickets 09+ add their write kind to it. A new write kind is one intent class in `writes.py`.
- Updated spec.md "Modules" so it says the write module does the writes.
