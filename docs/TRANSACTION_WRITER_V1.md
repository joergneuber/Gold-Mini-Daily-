# Sheets Transaction Writer v1

Status: implementation foundation on `multi-strategy`; no live spreadsheet writes performed.

## Write contract

- Every state transaction contains at least one append-only record in `EVENTS`, `QUARANTINE`, `OUTBOX`, `OUTBOX_RECEIPTS`, or `AUDIT`.
- Projection updates are restricted to `POSITIONS`, `PORTFOLIO`, and `CONTROL`.
- The transaction writer is the only layer allowed to call the Sheets `batchUpdate` method.
- `values.append` is intentionally not exposed.
- All cells are written as text. Financial decimals must already be exact decimal strings; binary floats are rejected by canonical hashing.
- The configured, versioned header for every touched tab is checked before and after the batch.

## TRANSACTIONS v1 marker columns

1. `schema_version`
2. `transaction_id`
3. `status` — `PREPARED`
4. `manual_input_ids_json`
5. `input_snapshot_hashes_json`
6. `event_ids_json`
7. `affected_tabs_json`
8. `replay_version`
9. `write_set_sha256`
10. `created_at_utc`
11. `publish_marker` — `GOOGLE_SHEETS_BATCH_V1`

The marker is appended in the same atomic `spreadsheets.batchUpdate` as all affected event, projection, audit, quarantine and outbox changes. `COMMITTED` is derived only after the marker and the complete expected write set pass read-after-write verification; it is not written as an independent status update.

## Recovery

- Same input IDs, event IDs, schema version and write-set hash derive the same transaction_id. The current versioned SHA-256 construction is a technical proposal; D4 leaves the final transaction_id format open.
- Existing matching marker plus complete read-back returns an idempotent committed result without another write.
- A definitive API rejection is reported as rejected; no automatic retry is attempted.
- An unknown response is resolved by reading the marker and every expected write.
- Complete marker + complete write set means committed.
- Marker with missing/mismatched write set, or append data without marker, is an integrity error.
- No marker and no observable append data after a lost response remains unknown. It is not treated as proof that the batch did not apply, and is never blindly retried.

## Limits and remaining gates

- The writer is not yet connected to a strategy producer or a complete manual-input processor; it now supports the atomic MANUAL_INPUT status transition and verifies the row snapshot. PROCESSED/QUARANTINED are provisional status labels.
- `MANUAL_INPUT` field schema and the stable ID creation mechanism still need to be finalized.
- Position/portfolio projection headers and instrument quantity/price/currency precision remain gated by the source audit.
- The actual private spreadsheet, dedicated automation identity and OAuth/API scope have not been selected or tested.
- The writer's tests use an in-memory fake client only. They do not claim Google API or live-sheet validation.
- The central single-writer Actions concurrency and the temporary `main` bridge are not yet deployed. The active main ruleset currently blocks a direct bridge commit; no protection rule has been bypassed.
