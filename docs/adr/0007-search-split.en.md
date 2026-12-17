# ADR 0007: Put keyword search and semantic search in separate components

## Context
We want to search tariff clauses, past incidents, and complaints both by keyword and by meaning, filtering by plan, circle, and date. Even if semantic search goes down, we need to be able to keep searching with keyword search.

## Options
1. Do both with a single OpenSearch.
2. Add pgvector to PostgreSQL and do both there.
3. Split them: keyword search in PostgreSQL, semantic search in Qdrant.

## Decision
We adopt option 3. The two result sets are merged with reciprocal rank fusion (RRF).

## Rationale
- With 1 and 2, if that component goes down, both searches stop. With 3, if one goes down, the other remains.
- Filtering on whether fraud investigation notes may be shown is done inside both searches. If they were removed after the results were produced, their existence could be inferred from counts and rankings.

## Trade-offs
- Documents are stored in two places. Documents that have not yet been loaded into semantic search are made identifiable by a marker (`indexed_at`) and are re-loaded after recovery.
- Embeddings are computed inside the service rather than being sent externally. A small model (384 dimensions) is used. Accuracy on Japanese and Hindi complaints has not been measured.
