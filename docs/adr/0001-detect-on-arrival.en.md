# ADR 0001: Detection is triggered by the arrival of records

## Context
Today, tariff misconfigurations and mediation device faults "go unnoticed for days." The existing monitoring raises more than 150 kinds of alarms, but detection is slow and investigation is manual. What we are building is monitoring that looks directly at the specified data flows.

## Options
1. At a fixed interval (for example, every minute), run SQL checks against the store.
2. Each time a record arrives, run checks triggered by that single record.
3. Put the checks, written in SQL, on a streaming SQL database (RisingWave, Materialize, etc.).

## Decision
We adopt option 2. Triggered by each arriving record, we check that record's calculation, the file sequence number, the record count, that subscriber's running total, and the previous arrival on each path.

## Rationale
- Values change only when a record arrives. Processing that runs when nothing has arrived ends up re-examining things that have not changed.
- With 1, people have to decide on and maintain a fixed value: the interval. Shortening the interval increases load; lengthening it delays detection.
- 3 has the advantage that checks can be written in SQL, but at the time we looked into it there were the following problems: window-closing output does not advance when input stops, and the free editions have restrictions on persisting state.

## Trade-offs
- "Something that should arrive does not arrive" cannot be found by the arrival of that record itself. This is found, triggered by the arrival of other records, by comparing aggregates against their usual values (ADR 0003).
- If all inputs stop at the same time, this mechanism cannot find it. This is handled not by detection but by system liveness monitoring.
