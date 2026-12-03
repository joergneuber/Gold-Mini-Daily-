# Notification Outbox v1

Status: deterministic identity, payload validation and delivery-state primitives implemented on `multi-strategy`. No notification has been sent by this module.

## Identity and payload

- `outbox_message_id` is currently proposed as SHA-256 over the versioned identity tuple `alert_type + event_id + recipient_id`. This is a technical proposal only; D4 leaves canonical serialization and final ID construction open.
- The same event, alert type and stable recipient ID resolve to the same message ID under the current proposal.
- The payload is recursively secret-redacted before hashing.
- A repeated message ID with the same payload hash is an existing message; the same ID with a different payload hash is an integrity conflict.
- Retry attempts retain the original message ID and, for idempotent recipients, use that ID as the deduplication key.

## Recipient capabilities

Every recipient profile must explicitly declare:
- stable recipient ID and recipient type,
- idempotency support,
- status-query support,
- deduplication-key field when idempotent,
- retry count, retry horizon, backoff bounds and jitter setting.

No numeric retry policy is activated by default.

## Delivery outcome

The only persisted outbox statuses are:
- `SENT` — requires a reliable recipient receipt.
- `FAILED` — includes permanent, transient-exhausted or unknown/manual-review outcomes.
- `SKIPPED_DUPLICATE` — requires proof of the original delivery.

No receipt means no final status yet. An SMTP send call alone is not treated as a reliable delivery receipt. An unknown SMTP outcome is not automatically resent; it requires manual review.

## Not yet implemented

- No SMTP or webhook dispatcher.
- No scheduled outbox worker.
- No actual recipient profile or retry values selected.
- No live delivery test.
- The outbox is only appended by the future state transaction; delivery occurs after that transaction is proven committed.
