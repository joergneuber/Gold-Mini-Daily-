# Manual event replay integrity preparation v1

Status: deterministic read-only event-log validation and ordering implemented; position/portfolio reducers are not yet enabled.

## Processing contract

1. Each row is validated against the event-type allowlist for its schema version.
2. Manual-entry events must pass canonical D3 event-ID verification.
3. Repeated event IDs with identical immutable business content are treated as retry duplicates. `ingest_timestamp` is excluded from duplicate comparison because a retry may be ingested later.
4. Reuse of an event ID for different business content is an integrity error.
5. The remaining events are ordered by normalized UTC event timestamp, then ingest timestamp, then the documented deterministic sort-only tie-breaker.
6. A canonical event-log SHA-256 is calculated over the ordered, deduplicated business records.

## Fail-closed behavior

- Missing schema allowlist, unsupported schema version, malformed envelope, invalid D3 identity or conflicting duplicate ID rejects the snapshot.
- No missing timestamps are inferred.
- No event is silently rewritten.
- This function is read-only and has no Sheets client or write capability.

## Explicit non-goals

This is not yet a full D4.8 state replay engine. It does not interpret partial fills, create positions, derive OPEN/CLOSING/CLOSED, calculate VWAP/cost/FX, apply D1 entry snapshots, evaluate C1-C7 portfolio risk or update projections. Those reducers require the final instrument precision/units and strategy event mappings. The output is a validated deterministic event sequence and integrity fingerprint for those later reducers.
