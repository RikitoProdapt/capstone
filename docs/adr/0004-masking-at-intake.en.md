# ADR 0004: Mask at intake, and keep the reverse lookup table in a separate vault

## Context
Phone numbers, IMSI, IMEI, cell location and KYC must not appear in plaintext in the LLM, search indexes, or logs. At the same time, we want to keep per-circle analysis. Approved credits need to be applied to the actual numbers.

## Options
1. Each component masks just before sending data out.
2. Mask only once at intake, and from then on pass only masked values.
3. Use format-preserving encryption (FPE) so that values can be reversed anywhere with the key.

## Decision
We adopt option 2.
- Tokens are generated with a keyed hash (HMAC-SHA256). The same number always yields the same token. The format is `98XX-CIRCLE07-SUB_…`, retaining the prefix of the operator's number range and the circle.
- The table that maps tokens back to plaintext is stored encrypted in a separate database (the vault).
- Only four components are allowed to handle plaintext: intake, document intake, the vault, and remediation execution.

## Rationale
- With 1, a single component that forgets to mask causes a leak. 2 narrows the very scope that plaintext reaches.
- With 3, any component holding the key can reverse values anywhere. A hash cannot be reversed even with the key. The only way to reverse is to ask the vault, where permissions can be checked and access recorded.

## Trade-offs
- Rotating the key breaks the link to past tokens. Key version management exists only as a design and is not built in the prototype.
- If intake stops, everything downstream stops.
- Names written in free text (complaint bodies) cannot be found by pattern matching. The complaining subscriber's name is looked up in the ledger and removed, but third parties' names may remain.
