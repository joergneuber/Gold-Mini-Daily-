# Manual event ordering v1

Status: pure deterministic ordering primitive for the brokerless manual-entry path.

## Rule

1. Normalize the actual `event_timestamp` to UTC. It is the primary ordering field.
2. For equal event times, normalize `ingest_timestamp` to UTC.
3. For an exact remaining tie, use SHA-256 over canonical JSON containing the supplied D3 `event_id` and the recursively redacted payload.

The final digest is a sort-only tie-breaker. It is never an event ID, fill ID, deduplication key, or substitute for the D3 identity contract.

## Brokerless boundary

This project path uses manual execution entry. Broker `sequence_number` and `broker_order_id` are deliberately ignored, even if they appear in an input object. D4.6 permits those tie-breakers only under an explicitly configured broker profile with matching broker/account/stream scope; no such profile is enabled here.

## Limits

- This module does not generate event IDs or deduplicate events.
- It does not interpret event payloads, calculate fills, mutate positions, or replay portfolio state.
- It does not infer a missing event time; missing/invalid timestamps fail closed.
- The event type allowlist and D3 event identity must be validated by their respective layers before production use.
