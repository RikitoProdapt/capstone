# ADR 0002: Run the on-arrival checks on Apache Flink

## Context
The on-arrival checks read and write large state for every record. They hold running balance totals for 50 million subscribers, several days of usage records for duplicate matching, and the previous sequence number for each device. The peak is 20,000 records per second. Records must not be counted twice even when re-read.

## Options
1. Apache Flink (Java)
2. Kafka Streams (a Java library)
3. A Python stream processing library (Quix Streams, Bytewax, etc.)

## Decision
We adopt option 1. Ingestion (masking) and checks are separate Flink jobs.

## Rationale
- Per-key state, saving and restoring state, and "exactly-once" output are built in from the start.
- Because state is periodically copied to an external store, recovery is fast even as state grows. Kafka Streams recovers by re-reading the changelog, so recovery takes time when state is large.
- The Python libraries were either maintained by a single company or came from a developer that has since disbanded. We could not confirm a track record at this scale.

## Trade-offs
- The check code is in Java. The other services are in Python, so there are two languages.
- The burden of operating a Flink cluster increases.
- The comparison of candidates is based on secondary sources (explanatory articles, vendor comparisons). We have not verified against the body of the official documentation.
