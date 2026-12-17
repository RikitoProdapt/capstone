# ADR 0005: Separate the analytics store (ClickHouse) from the operational store (PostgreSQL)

## Context
There are two kinds of requirements for storage.
- Detail records and aggregates: 1.5 billion records are appended per day. They are not rewritten. They are counted by slicing on arbitrary columns.
- Alarms, incidents, approvals and audit records: the volume is small. State is updated. Consistency and immutable records are required.

## Options
1. Put both in one database.
2. Use a columnar database for analytics and PostgreSQL for operations.

## Decision
We adopt option 2. The analytics store is ClickHouse.

## Rationale
- Detail records are append-only, and the workload centers on aggregation over arbitrary columns. Columnar storage suits this.
- Pinot, Doris and StarRocks are strong at overwriting arrived records and at complex joins. We need neither this time.
- The approval flow updates multiple tables in a single transaction. PostgreSQL suits this.

## Trade-offs
- The figures for the same incident can drift between the two stores. The impact amount is recounted from the analytics store when it is shown on screen.
- In the prototype, loading is done by a Python loader. It is not enough for 20,000 records per second. In production it will be replaced with an official connector that loads from Kafka.
