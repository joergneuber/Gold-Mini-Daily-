# D4 implementation gap audit – 2026-12-04

## Scope and baseline

This audit records the implementation state observed on 2026-12-04. It is an engineering status document, not a declaration of production readiness.

- Repository: `joergneuber/Gold-Mini-Daily-`
- Development branch: `multi-strategy`
- Audited branch HEAD: `5782e57728e2201a2bc0aa28db68a2a64dc04eec`
- Audited main HEAD: `9b821bbbc346166eefe7c3e3592d1f2d290ccc6e`
- Main was not modified.
- Repository visibility: public. No private trade or portfolio records may be committed, cached, uploaded as artifacts, or printed in logs.

The D4.0.3 package (03.12.2026) is the requirements baseline. Its historical “no implementation” restriction described the documentation assignment at that time. The later explicit branch-specific authorization is handled in the conversation/work plan; it does not change the technical safety requirements below.

## Verified CI baseline on the audited HEAD

GitHub Actions run `47237942583`, run number 141, completed successfully on the exact audited HEAD.

- `python -m pytest -q -W error --strict-config --strict-markers tests/test_multi_strategy_*.py`: **118 passed** in 0.21 s.
- `python -m compileall -q multi_strategy tests`: passed.
- Apps Script syntax check using `node --check`: passed.
- Apps Script/Python MANUAL_INPUT snapshot-hash parity: passed.
- The optional forensic bundle steps were skipped because this was not a `[package-bundle]` commit.

This is the foundation suite only. It is not an end-to-end Sheets integration test, strategy regression test, backtest, or production acceptance test.

## Current implementation inventory

### Present in code

- `multi_strategy/schemas.py`: versioned event envelope validation, explicit timezone parsing, exact decimal-string parsing, secret redaction, and canonical D3 validation for manual-entry events.
- `multi_strategy/identifiers.py`: canonical identity and payload/hash primitives, including D3 manual event identity.
- `multi_strategy/event_ordering.py` and `event_replay.py`: deterministic ordering, validation, exact retry deduplication and event-log hashing for the manual event path.
- `multi_strategy/position_state.py`: pure fill lifecycle primitives; immutable first-entry snapshot; distinct partial fills; stop trigger is not a fill; exact decimal quantity totals; no inferred remainder, costs or FX.
- `multi_strategy/portfolio_risk.py`: pure C1–C7 permission/risk primitives, including shared risk budget, instrument-wide hedge blocker, atomic candidate batches, period-fixed 1R and drawdown lock/recovery.
- `multi_strategy/transaction.py`: Sheets batch transaction writer, stable transaction identity, PREPARED marker, append/projection validation, read-after-write verification and fail-closed unknown-outcome handling.
- `multi_strategy/quarantine.py` and `multi_strategy/outbox.py`: validation/quarantine and notification identity/delivery-decision primitives.
- `multi_strategy/sheets_client.py`: Sheets v4 client, explicit auth configuration, redacted errors, and a strict write whitelist limited to `appendCells`/`updateCells` with string values.
- `multi_strategy/sheets_layout.py`: required tab-name inventory and read-only layout inspection.
- `apps_script/MANUAL_INPUT_SUBMIT.gs`: submitted-input snapshot hash, metadata, status and row protection.
- `multi_strategy/strategy_registry.py`: provisional registry for the four strategies.
- `multi_strategy/sync.py`: read-only preflight entry point.
- `.github/workflows/multi_strategy_state.yml`: branch-gated state-worker workflow, currently preflight-only.
- `.github/workflows/multi_strategy_unit_tests.yml`: isolated foundation test workflow.

### Required Google Sheets tabs

The code currently defines these ten required tabs:

1. `MANUAL_INPUT`
2. `EVENTS`
3. `POSITIONS`
4. `PORTFOLIO`
5. `TRANSACTIONS`
6. `QUARANTINE`
7. `OUTBOX`
8. `OUTBOX_RECEIPTS`
9. `AUDIT`
10. `CONTROL`

This is a required-name contract only. The repository does not establish that a real private spreadsheet exists, that all ten tabs are present, or that its actual headers/permissions match the code. No spreadsheet ID or live sheet contents are assumed here.

## Critical integration gaps

### 1. Instrument and numeric contract – OPEN

The code intentionally accepts exact decimal strings but does not yet define the actual Gold instrument contract. Before producer integration, the project must establish from the intended instrument and account model:

- canonical `instrument_id` and source/instrument identity;
- quantity unit and price unit;
- price currency and account/base currency;
- quantity/price precision and any permitted increment, if the instrument actually imposes one;
- whether any conversion multiplier exists (do not assume a broker lot or contract multiplier);
- actual costs/fees and FX evidence, with unknown values never treated as zero;
- display formatting separately from calculation precision.

No broker lot size, contract multiplier, tick size, quantity step, broker symbol, or broker execution identifier is inferred by this audit. No arbitrary rounding or quantization may be introduced.

### 2. MANUAL_INPUT contract – OPEN

The Apps Script and Python hash logic protect a submitted snapshot, but the complete business header schema and event decomposition are not yet finalized against D1–D3/B5. In particular:

- stable retry behavior for `manual_input_id` must survive retries and re-submission scenarios;
- the mapping from one submitted input to one or more internal events must be explicit;
- each actual partial fill remains its own event;
- `manual_execution_ref` remains optional and user-supplied;
- `event_id`, `manual_input_id` and `manual_execution_ref` must remain distinct.

### 3. Event replay to position/portfolio projection – NOT CONNECTED

The current replay module validates, orders and deduplicates events, but it does not apply the resulting event stream to `PositionState`, derive `POSITIONS`, or calculate `PORTFOLIO` projections. The fill lifecycle and C1–C7 risk modules are pure primitives and are not yet connected to the replay/transaction pipeline.

A complete reducer must preserve the D1 first-fill snapshot, D2 lifecycle, B5 partial-fill semantics, scope isolation and the C1–C7 protected rules. It must not infer fills from stop triggers or create orders.

### 4. Sheets transaction orchestration – PARTIAL

The transaction writer exists and has a substantial unit-test suite. However:

- `sync.py` supports only `--preflight-only`; it does not process MANUAL_INPUT or invoke the transaction writer.
- There is no live private spreadsheet acceptance evidence.
- Lost-response behavior has not been fault-injection-tested against a separate private test spreadsheet.
- Sheets does not provide a general compare-and-swap primitive; manual concurrent edits during a commit window remain an operational risk.
- No production automation identity, final OAuth grant, enabled API, private spreadsheet access or backup/restore process has been verified.

The transaction module's unit tests are not a substitute for Google API integration/recovery tests.

### 5. Strategy producers – NOT READY

The registry remains provisional:

| Strategy | Current source state | Live producer |
|---|---|---|
| Trendfolge V1e | Legacy monolith | Not integrated |
| Range-Ausbruch | Legacy monolith | Not integrated |
| Charttechnik C – Reversal | Test/research sources | None |
| Mean Reversion | Backtest source | None |

Strategy versions, management profiles and final strategy/setup/signal identity contracts remain unresolved. No strategy is ready to emit production EVENTS. Existing strategy rules must be audited individually before adapters are activated; historical backtest code must not silently become live management logic.

### 6. Outbox delivery – PARTIAL

Outbox identity, validation, receipt and delivery-decision primitives exist. There is no connected sender/dispatcher, recipient configuration, persistent transaction-to-outbox production path, or end-to-end receipt/recovery proof. Existing Classic alert code and Actions cache are not a replacement for the D4 outbox.

### 7. Workflow deployment – PRE-FLIGHT ONLY

The state worker currently runs only a read-only spreadsheet preflight. It is branch-gated and does not process business data or write Sheets state. The workflow's main-branch dispatch bridge is not deployable until the workflow is present on the default branch and an explicitly authorized deployment path exists. Do not modify `main` or `mini_daily_gold.yml` as part of this development work.

## Recommended implementation sequence

1. Finalize the instrument/quantity/price/currency/cost contract from the actual intended instrument and account model; do not guess.
2. Finalize the MANUAL_INPUT headers, stable input identity and event decomposition.
3. Implement and test a pure event-to-position reducer that composes existing replay and position lifecycle primitives.
4. Implement deterministic POSITIONS/PORTFOLIO projections and bind them to C1–C7 without changing protected rules.
5. Connect the validated input/replay/projection pipeline to the existing transaction writer.
6. Add a private test spreadsheet and perform fault-injection tests for accepted batch/lost response, rejected batch, partial visibility, concurrent edits and recovery. No private data enters GitHub.
7. Connect outbox creation in the same transaction, then separately add delivery and receipt reconciliation.
8. Only after strategy-specific audits, add producers one by one. Keep Charttechnik C and Mean Reversion blocked until their live contracts are independently validated.
9. Complete end-to-end, strategy, recovery and operational acceptance before any production cutover.

## Safety invariants

- Development changes stay on `multi-strategy`; `main` and `.github/workflows/mini_daily_gold.yml` stay untouched.
- No broker API, order placement, cancellation or automated trade execution.
- A stop/trigger is not an execution fill.
- No synthetic broker/order/client-order/fill identifiers.
- Exact decimal strings for booking-relevant quantities and prices; no silent float conversion or rounding.
- Missing costs/FX are unknown, not zero.
- Private trade/portfolio state never enters the public repository, Actions cache, artifacts, logs or job summaries.
- No producer is production-enabled while its identity, strategy version, management profile and data contract remain provisional.

## Conclusion

The branch contains a substantial and CI-green technical foundation. It is not yet a complete Multi-Strategy operating system. The highest-value next implementation is not another isolated helper: it is the missing integration from validated manual input → canonical events → deterministic replay → position/portfolio projection → atomic Sheets transaction. Instrument and manual-input contracts must be finalized first so that integration does not bake in invented units or precision.
