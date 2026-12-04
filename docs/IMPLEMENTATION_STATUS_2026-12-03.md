# Multi-Strategy implementation status – 2026-12-03

## Repository snapshot

- Repository: joergneuber/Gold-Mini-Daily-
- Development branch: multi-strategy
- Branch HEAD before this status note: 5f0c9e8c75041fa5251b058d88f72021bfb31005
- main HEAD checked during this work: 9b821bbbc346166eefe7c3e3592d1f2d290ccc6e
- main was not modified.
- mini_daily_gold.py and .github/workflows/mini_daily_gold.yml on main were not modified.

## Implemented on multi-strategy

- Versioned input/event validation helpers, UTC timestamp normalization, exact decimal-string validation and redaction-before-hashing.
- Read-only Sheets metadata/layout client and required-tab inspection.
- Sheets client write whitelist: appendCells/updateCells only; userEnteredValue stringValue only; no delete/clear/format/formula operations.
- Transaction writer with one atomic batch for append-only records, projection updates, MANUAL_INPUT status transition and PREPARED transaction marker; read-after-write verification and fail-closed unknown-outcome handling.
- MANUAL_INPUT Apps Script draft with snapshot hash, submitted timestamp, status and row protection.
- Outbox identity/state foundation; no sender/dispatcher connected.
- Read-only sync entrypoint: python -m multi_strategy.sync --preflight-only.
- Provisional four-strategy source registry.
- Observation-only legacy status adapter for V1e and Range-Ausbruch; Charttechnik C and Mean Reversion are explicitly BLOCKED for live production.

## Current strategy-source status

- TREND_FOLLOWING_V1E: legacy live status function exists in mini_daily_gold.py; still monolithic and replay-based.
- RANGE_BREAKOUT: legacy live status function exists in mini_daily_gold.py; still monolithic.
- CHARTTECHNIK_C_REVERSAL: test/backtest source only; no production live entrypoint.
- MEAN_REVERSION: backtest source only; no production live entrypoint.

The strategy IDs are provisional. strategy_version and management_profile_id remain unassigned. No strategy is ready for EVENTS production.

## Verification

Latest branch CI run reviewed: 47156352940.
- 57 tests passed.
- Python compileall passed.
- Apps Script JavaScript syntax check passed.
- Workflow configuration tests passed.
- No new backtests were run.
- No live Google Sheets connection or write was performed.

## Not production-ready / remaining blockers

1. No actual Google spreadsheet has been connected or schema/header contract finalized.
2. No dedicated Sheets automation identity or credentials have been configured.
3. No event_id canonicalization or final manual_input_id / transaction_id / outbox_message_id format has been approved. Current deterministic ID approaches are proposals only.
4. Strategy versions and management profiles remain unassigned.
5. The V1e cooldown calendar-day/trading-day mismatch and Range PREPARE target mismatch require explicit resolution.
6. V1e and Range still need controlled adapters with explicit source-bar timestamps and exact decimal provenance.
7. Charttechnik C and Mean Reversion need separate live producers and strategy-specific rule/regression audits.
8. The event-sourced position/portfolio replay engine and full D1-D3/B5/C1-C7 rules are not connected.
9. Outbox dispatch, delivery receipts and recovery are not connected.
10. The sync worker currently performs read-only preflight only; it does not process MANUAL_INPUT or write state.

## Main bridge and branch protection

The main-trigger workflow exists only on multi-strategy at present and is dormant. The same file must be added to main before GitHub workflow_dispatch can be used as the default-branch bridge.

The repository rulesets currently prevent this deployment path:
- Protect-main-from-ChatGPT: main requires a PR and one approving review; no bypass actor is configured.
- Restrict-all-branches-except-multi-strategy: no temporary PR branch can be created by this connection.

No rule was bypassed and main was not changed. The bridge remains dormant until the repository owner authorizes a compliant PR path. The worker is additionally gated by the repository variable SHEETS_SYNC_ENABLED; this implementation does not create or change that variable.

## Future cutover

main remains the production/default branch for now. It is not to be removed or replaced until Multi-Strategy has passed functional, recovery, regression, data-quality and operational validation and the cutover receives explicit approval.

## Pre-existing branch-only workflow differences

The initial comparison of main against multi-strategy shows two workflow-only differences that predate this implementation work:
- gold_trade_alerts.yml adds an if guard restricting that workflow to refs/heads/main.
- mini_daily_gold.yml adds the same main-only guard to the run job.

These two files were already different when this work began and were not edited during this implementation. Their corresponding files on main remain unchanged. The new Sheets worker is a separate workflow file.

## Forensic source bundle

The unit-test workflow now supports a one-time source bundle when a push commit message contains [package-bundle]. It packages the complete main...multi-strategy file diff, includes CHANGESET.txt and SHA256SUMS.txt, and uploads a GitHub Actions artifact. The package step is otherwise skipped on ordinary commits.


## Follow-up hardening – 2026-12-03

After the status snapshot above, two fail-closed validations were tightened:

- Event secret redaction now covers the complete event envelope, including `scope` and unrecognized top-level extension fields, not only `payload`.
- `validate_event_envelope` now requires an explicit, non-empty supported-event-type allowlist. Unknown or unregistered event types cannot pass by omitting the allowlist.

Verification on the exact changed source files in the local working copy:
- `python -m pytest -q -W error tests/test_multi_strategy_*.py`: 58 passed.
- `python -m compileall -q multi_strategy tests`: passed.
- Apps Script syntax check: passed.
- Apps Script/Python snapshot-hash parity: passed.

The last observed GitHub Actions green run before these two follow-up commits was run 47160108130 (57 tests) on commit 861c6f302972bcf6b108cb615437e1f481c085d5. No GitHub Actions run was returned for the subsequent follow-up commits; the 58-test result above is therefore a local verification, not a claimed remote CI result.


## D4.6 manual event ordering – 2026-12-03

Added `multi_strategy/event_ordering.py` as a pure ordering primitive for `source=manual_entry` only:
- primary: normalized UTC `event_timestamp`;
- tie-break: normalized UTC `ingest_timestamp`;
- final sort-only tie-break: SHA-256 over canonical `event_id` + redacted payload.
- Broker `sequence_number` and `broker_order_id` are never consulted on the manual path.
- The sort digest is not an event ID, fill ID or deduplication key. D3 remains authoritative.
- Invalid timestamps, missing IDs/payloads, and non-manual sources fail closed.

Latest local verification after this addition:
- `python -m pytest -q -W error tests/test_multi_strategy_*.py`: 61 passed.
- `python -m compileall -q multi_strategy tests`: passed.
- Apps Script syntax and Python/Apps Script snapshot-hash parity: passed.

This remains an ordering primitive only. It does not generate D3 IDs, deduplicate events, interpret fills, replay positions or calculate portfolio risk. Those steps remain gated by the unresolved instrument precision/units, exact D3 identity contract and first-fill snapshot versioning.



## Follow-up hardening – 2026-12-03 (continued)

The next forensic review identified and corrected the following fail-closed validation gaps on `multi-strategy`:

- Projection `updateCells` writes are now bounded by the configured tab schema width.
- Append-key preflight and recovery readback now require complete columns beginning at A and covering the full configured schema; finite row ranges can no longer hide earlier keys.
- Quarantine retry classification now compares source, schema version, error code, redacted scope, redacted payload hash and stable manual input identity. A changed validation outcome is not silently collapsed into a duplicate.
- Outbox receipts validate optional identifiers as non-empty strings, reject malformed or self-referential duplicate references, and expose an explicit message/recipient context-binding validator.
- Both delivery receipt and delivery-decision error classifications reject non-string/unhashable values through the domain validation error rather than leaking a Python `TypeError`.
- Event-type allowlists reject scalar strings and unhashable members before constructing the allowlist set.

Verification:
- GitHub Actions run 47193586586: success for transaction, quarantine and outbox validation tests, Python compilation, Apps Script syntax and hash parity.
- GitHub Actions run 47193720722: success for the follow-up malformed outbox classification test.
- The final allowlist-input validation and its tests were pushed after those successful runs; a new push-triggered workflow run is required before claiming the complete current HEAD as CI-verified.
- No backtests, live Sheets operations, broker calls or writes to `main` were performed.


Further checks after the preceding note:

- The transaction writer now requires the EVENTS append key index to point to the configured header named event_id; a caller cannot accidentally deduplicate against event_type or another column.
- Outbox status derivation now rejects receipt collections that mix message IDs or recipient IDs. A SENT receipt for one message can no longer make another message appear delivered.
- GitHub Actions run 47194197058: success on commit 8c0cc8cf92b0702252cb0ab8a588f291244ccc44, including all foundation tests, Python compilation, Apps Script syntax and hash parity.
- The full D4.8 global event-log integrity/replay/recovery engine is still not implemented. It remains deliberately gated: D3 event-ID construction, final event schema, instrument precision/units and strategy event producers are not yet finalized. No incomplete replay engine is being presented as production-ready.


## D3 identity and transaction recovery hardening – 2026-12-03

The manual-entry D3 identity primitive is now implemented and documented in `docs/EVENT_IDENTITY_V1.md`:

- Versioned SHA-256 identity over schema version, fixed source `manual_entry`, stable `manual_input_id`, event type, normalized UTC event timestamp, zero-based deterministic event ordinal, and hashes of recursively redacted scope and payload.
- Equivalent timezone representations normalize to the same event identity.
- The ordinal distinguishes multiple same-type events within one submitted input, including otherwise identical partial fills. It is an internal deterministic index, not an invented broker/order/fill ID.
- The builder is a primitive only; strategy/event producer integration remains gated until event decomposition, source provenance and instrument units/precision are mapped.

Additional transaction-integrity corrections:
- Persisted transaction IDs are recomputed from marker schema version, canonical input/event ID lists and write-set hash during every TRANSACTIONS scan. A structurally valid but tampered marker ID is rejected as an integrity error.
- The transaction event_ids set must exactly equal the event_id values in the transaction's appended EVENTS rows. Missing or extra IDs are rejected before the batch write.

Verification:
- GitHub Actions run 47196568581: success for persisted transaction marker identity verification and all foundation checks.
- GitHub Actions run 47196669808: success for exact EVENTS/transaction ID correspondence and all foundation checks.
- GitHub Actions run 47196835711: success for manual D3 identity determinism, ordinal separation, scope/payload binding, UTC-equivalent timestamps and invalid input rejection; Python compilation, Apps Script syntax and snapshot-hash parity also passed.
- A docs-only follow-up run for the current documentation HEAD is being checked separately.
- No backtests, live Sheets operations, broker calls or writes to main were performed.


## Canonical D3 validation enforcement – final CI check

- `validate_event_envelope` now requires `event_ordinal` for `source=manual_entry` and recomputes the D3 ID from the normalized, redacted event data. Arbitrary or stale manual event IDs are rejected.
- The initial CI run exposed a stale assertion in the existing test fixture; the assertion was corrected to compare against the canonical ID builder.
- GitHub Actions run 47197179612: success on commit c4922e4060f69d1c2f78c10e785e8f06e0f860a0. All 83 foundation tests passed; Python compilation, Apps Script syntax and Python/Apps Script snapshot-hash parity passed.


## D4.8 event-log replay preparation – 2026-12-03

Added `multi_strategy/event_replay.py` and `docs/EVENT_REPLAY_V1.md`:

- Validates every manual event against its versioned event-type allowlist and canonical D3 ID.
- Collapses exact retry duplicates by event ID and immutable business content; later ingest timestamps do not create a second business event.
- Rejects event-ID reuse with changed business content.
- Sorts the deduplicated event sequence deterministically and calculates a canonical event-log SHA-256 independent of input row order.
- This is deliberately read-only. It does not yet create/update positions, calculate fill VWAP/cost/FX, apply D1 snapshots or C1-C7 risk reducers.
- GitHub Actions run 47197373840: success on the replay module/test commit. All foundation tests, Python compilation, Apps Script syntax and snapshot-hash parity passed.


## Deterministic retry selection hardening – 2026-12-03

A forensic review found that deduplication previously retained whichever retry row appeared first in the source snapshot. Because the retained event's ingest timestamp participates in the documented event ordering, a shuffled input snapshot could retain a different retry representation.

Correction:
- Validate all candidate events first, then sort by the documented manual event order before deduplication.
- For an exact retry group, retain the earliest normalized ingest timestamp deterministically.
- Duplicate event ID reporting and the retained event sequence are now independent of source row order.
- Regression test evaluates both input permutations and compares retained events, duplicate IDs and event-log hash.

Verification:
- GitHub Actions run 47201630347: success on commit 20fa0ca9fa557f7d0406211ec114c933f407c30d.
- Foundation tests, Python compilation, Apps Script syntax and Python/Apps Script snapshot-hash parity passed.
- No live Sheets writes, broker calls, backtests or writes to `main` were performed.


## D1/D2 position lifecycle and C1-C7 risk primitives – 2026-12-04

Added pure, fail-closed technical foundations; these are not yet connected to a live producer or Sheets projection.

### D1/D2 and B5 fill lifecycle
- The first actual ENTRY fill creates an immutable entry snapshot containing the first fill identity, UTC timestamp, exact quantity/price strings and redacted canonical payload/hash.
- Every actual partial entry/exit remains a separate immutable fill record; same-ID exact retries are idempotent and conflicting reuse is rejected.
- Exit fills cannot precede entry fills or exceed total actual entry-filled quantity.
- Position lifecycle is restricted to OPEN/CLOSING/CLOSED. A stop trigger moves OPEN to CLOSING but never creates a fill. Only actual exit fills can close the position.
- DATA_ERROR is tracked independently and never changes the lifecycle.
- Quantity aggregation uses exact decimal arithmetic and does not apply an instrument-specific quantization rule. No order remainder is inferred; no costs or FX are defaulted to zero.

### C1-C7 portfolio permission primitives
- Shared initial-risk budget is evaluated across strategy positions, including CLOSING positions.
- Instrument-wide opposite-direction exposure blocks new signals as CONFLICT without closing existing positions.
- Simultaneous candidate batches are evaluated atomically. If the shared 2.0R budget is exceeded, all otherwise eligible candidates conflict; no priority or automatic size-down is applied.
- The period 1R euro value is immutable within the supplied calendar period.
- C7 implements the 10% lockout and <=5% recovery threshold with two full clean cycles. DATA_ERROR cycles do not qualify.

### Explicit limitations
- These are pure reducers/permission primitives and are not yet wired to EVENTS ingestion, POSITIONS/PORTFOLIO projection, or Sheets transaction plans.
- The caller must supply verified strategy/instrument mapping, exact event payloads, initial-risk values, calendar period and authoritative equity/high-water-mark observations.
- Instrument precision, contract sizing, costs/FX, strategy-specific fill mapping, CRV_BREACH treatment and actual account baseline remain gated. No values are inferred.
- No live Sheets writes, broker calls, orders, backtests or main-branch changes were made.


## Current verification follow-up – 2026-12-04

A new precision regression test initially failed because Decimal.normalize() applies the active decimal context and can round long coefficients. The canonical decimal formatter was changed to render the exact fixed-point string and strip only insignificant trailing fractional zeroes. The same formatter is used by the position-fill and portfolio-risk layers.

The subsequent GitHub Actions run is being monitored against the branch head; earlier failed runs are retained in history and are not represented as passing.
