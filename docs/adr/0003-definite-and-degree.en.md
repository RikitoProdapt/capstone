# ADR 0003: Split detection into "clear-cut" and "degree-only" cases, and rank the degree side without drawing lines

## Context
Some checks can state definitively, by looking at a single arriving record, whether it is correct or wrong (amount mismatch, unbilled usage, duplicates, balance mismatch, sequence number gaps, record count differences, total differences). On the other hand, some things cannot be stated definitively from a single record and appear only as changes in volume or in how records arrive, such as "a device's data records dropped by 90%" or "a device's files are later than usual."
The definite-side checks have no time-driven mechanism. A sequence number gap is only known when the next file arrives, and a record count difference only when the closing row arrives. Gaps such as a device stopping so the next file never comes, or the closing row never coming, cannot be caught on the definite side.

## Options
1. Set a threshold per check ("alarm on a 20% drop from the previous day," etc.).
2. Set one global ratio or probability criterion, and raise an alarm when it is met.
3. Set no thresholds. Enumerate what to watch and its axes, line up multiple measures comparing each axis value with the past, and rank them by size of deviation. The person looking at the table (or the watcher agent) makes the judgment.

## Decision
We adopt option 3.
- For clear-cut cases, the definite side (Flink) raises an alarm on the spot.
- The degree side watches only what the definite side cannot catch. It does not create alarms automatically.
- The degree side does not keep tables. When a person or the watcher agent queries, it builds them for the specified time width (`GET /degree/tables`, the copilot tool `get_degree_tables`; both read the same thing).
- The comparison baseline is the same time slot in the past (the previous day, the same weekday in the previous week), counting only what had arrived by the same point in time. The measures shown side by side are median, min, max, z, pct and ratio, rather than squeezing them into one.
- What to watch is enumerated (usage records, files, recharges, logs, settlement). These items rarely change.
- Storage follows `docs/contracts.md` 5.2. We keep both the raw records and a cache of computed results that can be rebuilt from the raw records at any time. The time width is decided by the querying side.

## Rationale
- Thresholds have to be decided on and maintained by people. With many things to watch and many axis values, they cannot be maintained, and the usual values also move.
- Even a 3% drop overall can be a 90% loss on a specific device. Slicing by axis and ranking finds it.
- Keeping the judgment outside the table means that even if the watcher agent stops, a person can look at the same table and make the same judgment.
- Comparing "what had arrived by the same point in time" keeps devices that usually arrive late from looking "low."

## Trade-offs
- Nothing is noticed unless someone goes to look. The watcher agent's interval and authority (what it creates when it looks at the table and judges something to be wrong) have not been decided (`_scratch/to-confirm.md`).
- A single look cannot tell whether something is late or missing. Re-examining the same time slot from a later point in time tells you.
- We have not measured the cost at production volume (cache refresh, queries combining the past 8 weeks).
