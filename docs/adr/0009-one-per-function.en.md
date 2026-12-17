# ADR 0009: The prototype runs one instance per function

## Context
In production, each component runs on multiple machines, because the system must keep running when one machine goes down and must be able to scale with the volume of records. For the prototype, the problem statement says that "running locally with Docker Compose is sufficient."

## Options
1. Build the same multi-machine configuration as production on a small machine (Kubernetes).
2. Run one container per function.
3. Combine everything into a single program.

## Decision
We adopt option 2. The way components are divided and connected, and the partitioning around where plaintext is handled, are the same as in production. Only replication and load distribution are omitted.

## Rationale
- 1 takes significant effort to assemble and to troubleshoot.
- 3 erases the boundaries between components, so the production shape cannot be verified.
- 2 lets us verify that "when processing is stopped and brought back, it resumes where it left off and does not double count."

## Trade-offs
- We cannot verify that "detection continues while one machine is down." This is stated explicitly as unverified.
- Replication lag and defects that appear only across machines do not show up in the prototype.
