# ADR 0011: Per-subscriber checks drop state that is no longer needed and keep only a short window's worth

## Context
The per-subscriber checks (`SubscriberChecks`) kept the contents of usage records, normal ones included, for the retention period (7 days). There were three purposes:
checking for resends, serving as the reference for duplicate-charge checks, and re-evaluation when a tariff arrives later. The state is determined by "records per second × retention period",
and at the target of 20,000 records per second it comes to about 12 billion records, about 3.4 TB. Measured locally at production density (50 million subscribers), throughput kept dropping once the state exceeded
the memory given to RocksDB, falling to about 1/10 at 3.5 GB of state (`evidence/load/2026-12-15-checks-bottleneck.md`).
In both volume and speed, a design that grows in proportion to the number of days or the flow rate is not sustainable.

## Options
1. Keep the current design, add more workers, and hold TB-scale state on fast disks and large memory.
2. Change where the state is kept (memory, ClickHouse).
3. Set how long each record is kept by "what it is needed for, and until when", and drop what is no longer needed.

## Decision
We adopt option 3.

- The rating checks (`UNRATED_USAGE`, `RATING_MISMATCH`, `INVALID_ZERO_RATING`) check each arriving record against the tariff on the spot.
  They do not keep the contents of usage judged normal. Only records that produced a finding are kept, for resolution and correction.
- Re-evaluation when a new tariff version arrives does not walk the check state; instead, it pulls "usage on that tariff after the version's effective start" from ClickHouse
  and feeds it back through the checks. The re-feed happens only after confirming that all usage the checks evaluated before the version arrived has landed in ClickHouse.
  Evaluation and how findings and alarms are emitted stay inside the checks (a single path).
- Resend checking (`record_id`) and the duplicate fingerprint are kept as hashes, not contents, and only for the window (default 1 hour, measured by arrival time).
- The balance ledger collapses segments older than the window and keeps only a little per subscriber (the same idea as before, with the period aligned to the window).
- The window is configurable (`CHECKS_SUBSCRIBER_WINDOW_MINUTES`). It was initially set provisionally to 6 hours, but on 2026-12-15 the owner decided on 1 hour.
  Once the operator's actual delays and resends are known, it will be adjusted to match.

## Rationale
- Even with a different store (2), holding the same volume runs into the same problem. TB-scale state does not fit in memory, and ClickHouse is poor at per-record reads and writes.
  Option 1 works, but the number of machines, the cost and the recovery time (restoring TB-scale state from a checkpoint) keep growing in proportion to the flow rate and the number of days.
- Re-examined purpose by purpose, none of the reasons requires keeping normal records for long. Rating evaluation does not need the records (a resent record gets the same `finding_id`).
  Keeping raw records for a long time is the store's job, and normal records are all in ClickHouse anyway.
- The state levels off at one window's worth and does not grow as days pass. At 20,000 records per second and 1 hour, it is expected to be about 25 GB (an estimate; `evidence/load/2026-12-15-checks-throughput.md`). At this size, most of the state
  can fit in the workers' memory, which falls in the fast region that was measured.

## Trade-offs
- Re-evaluation when a tariff arrives late is delayed by a few minutes because it goes through ClickHouse. If ClickHouse or the loader is down,
  re-evaluation stops too (the regular checks do not stop). Usage is retained in ClickHouse for at least as long as a tariff can be backdated.
- The re-feed volume can reach tens of millions of records for a version of a heavily used tariff. A mechanism to throttle the feed rate is needed.
- Records that arrive later than the window are not reflected in the in-stream checks (balance continuity, duplicate charges, resend checking). Catching them requires a daily reconciliation
  (batch checks in ClickHouse). This has not been built yet.
- Tests that confirm "the final result is the same whichever of the tariff or the usage arrives first" now need ClickHouse and the loader.
