# ADR 0008: Do not ingest the existing 150 alarm types (assumption)

## Context
The problem statement says "revenue assurance monitors more than 150 types of alarms" and gives five examples. The breakdown of the rest is not given. We cannot interview the customer.

## Decision
We make the following assumptions.
- The existing monitoring is slow to detect, and investigation is manual. To replace it, we build new monitoring that watches the specified data flows directly.
- We do not build an intake for receiving alarms from the existing monitoring tools.
- The existing 150 types will be migrated to this system's checks one by one. In the prototype, we built 11 types of checks.

## Rationale
- We do not build things by guesswork when their breakdown is unknown.
- Ingesting the existing alarms would carry over the "slow detection" as it is.

## Trade-offs
- Migrating the remaining types requires confirming the breakdown with the customer.
- Adding a check means adding one more to the on-arrival checks. The load at 150 types has not been measured.
