# D3 manual event identity v1

Status: technical identity primitive implemented on `multi-strategy`; producer integration remains gated.

## Canonical identity

For brokerless manual-entry events, `manual_event_id` returns:

`evt_` + lowercase SHA-256 of canonical UTF-8 JSON with sorted keys and compact separators.

The versioned identity material contains:

1. `identity_version = manual-event-id-v1`
2. `schema_version`
3. `source = manual_entry`
4. stable `manual_input_id`
5. `event_type`
6. normalized UTC `event_timestamp` (microsecond precision)
7. `event_ordinal` (zero-based integer within the submitted manual input)
8. SHA-256 of recursively redacted `scope`
9. SHA-256 of recursively redacted `payload`

Binary floating-point values are rejected by canonical serialization. Exact financial values remain decimal strings.

## Why the ordinal exists

A single submitted manual input may produce multiple immutable event records. Event type separates different event roles; the ordinal separates multiple records of the same type within one input, including otherwise identical partial executions. The ordinal is assigned deterministically by the input-to-event mapper and must be preserved unchanged on retry/recovery.

The ordinal is not a broker order ID, fill ID, execution reference, or external identifier. The implementation does not invent any external identifier. `manual_execution_ref` remains optional user-provided evidence and is not treated as globally unique.

## Retry and integrity behavior

- Same input identity, event type, normalized event time, ordinal, scope and redacted payload produce the same event ID.
- A different event type, time, ordinal, scope or payload produces a different ID.
- Equivalent timezone representations of the same instant normalize to the same event ID.
- The input snapshot and transaction layer must still reject reuse of a `manual_input_id` with changed submitted data. A changed payload must not be used to manufacture a second valid processing attempt.
- The transaction writer requires the set of transaction `event_ids` to match exactly the `event_id` values in its appended `EVENTS` rows.

## Boundaries

This primitive does not infer event granularity, create event payloads, select strategy versions, interpret fills, replay positions or calculate risk. The event mapper must assign stable ordinals according to the already-defined event decomposition (for example, each actual partial fill remains its own `FILL_EVENT`; cost and FX records remain separate event types). Strategy producer integration remains blocked until source-bar provenance, instrument units/precision and D1/B5 mapping are complete.

This v1 identity is a deterministic implementation contract for the manual-entry path. It does not enable broker event ordering or broker integrations.


## Enforcement

`validate_event_envelope` now enforces this identity for `source=manual_entry`: it requires the stable `manual_input_id` and zero-based `event_ordinal`, recomputes the canonical ID from the validated/redacted event envelope, and rejects a supplied `event_id` that does not match. Non-manual sources are not implicitly assigned this manual identity scheme.
