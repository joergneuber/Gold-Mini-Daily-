# Gold reference and monetary risk input contract – 2026-12-04

## Decision record

The user selected **Model A with automatic Model B safety fallback**:

- The EUR monetary risk model remains part of the target architecture.
- Monetary calculations and permissions may be enabled only when every input required by the specific calculation is present, exact, fresh, and plausible.
- Until then, the system remains in Model B safety mode: gold-underlying strategy monitoring and alerts only; no unsupported EUR risk, account exposure, warrant P&L, or loss-at-stop claims.
- Missing, stale, malformed, contradictory, or unverified inputs are not zero and are not estimated. The affected monetary function fails closed.
- The gold underlying reference and any actual manual warrant/account values remain separate data domains.

This decision does not change protected C1–C7 rules. It defines a readiness gate around their monetary inputs.

## Gold underlying reference

The strategy domain stores and evaluates only a gold-underlying reference. It does not retrieve, infer, reconstruct, or synthesize an Optionsschein quote.

A market observation must carry provider and feed identity, explicit instrument identity, exact decimal price string, explicit three-letter currency, explicit provider-defined price basis, source timestamp and ingestion timestamp.

The validator requires the caller to supply an explicit positive freshness limit and current UTC timestamp. There is deliberately no default freshness threshold in code. An observation outside the configured limit is retained as STALE metadata but is never decision-eligible. Invalid or future timestamps are rejected. Ingestion time may not precede source time.

A manual gold entry reference is separately represented and validated. It requires a reference ID, instrument identity, exact decimal price, currency, price basis and capture timestamp.

Not defined by this contract: troy-ounce/gram/unit semantics, contract size, quantity, multiplier, tick, decimal precision policy, exchange/session, exact provider product/feed definition or an approved freshness threshold. These must not be inferred from an example such as 3.765 USD.

## Monetary EUR risk model – Model A

The monetary input gate is intentionally independent of the gold price. It accepts only a complete manually supplied EUR snapshot with:

- calendar period key (YYYY-MM);
- period-fixed 1R amount in EUR;
- initial account equity in EUR (K0);
- realized P&L in EUR;
- unrealized P&L in EUR;
- prior high-water mark in EUR;
- as-of timestamp;
- source explicitly identified as MANUAL_USER.

All monetary amounts must be finite exact decimal strings. The snapshot must be fresh under an explicitly configured age limit. K0 and prior high-water mark must be positive. Computed equity must remain positive.

The validator computes:

E_t = K0 + realized P&L_t + unrealized P&L_t

H_t = max(H_(t-1), E_t)

DD_t = ((H_t - E_t) / H_t) * 100

It does not derive P&L from gold price movement, warrant terms, leverage, quantity, FX, or a quote. If the user cannot provide an actual defensible EUR value, the snapshot is incomplete and monetary permissions remain blocked.

The existing portfolio primitives remain responsible for the protected C2/C6 period lock and C7 lock/unlock lifecycle. The new input validator does not replace them and does not itself persist or grant portfolio permission.

## Failure behavior

- No price or missing required field: no valid observation/snapshot; affected decision is blocked.
- Stale gold observation: STALE, decision_eligible = false.
- Stale monetary snapshot: validation error; monetary permissions blocked.
- Float, non-finite, zero/negative prohibited value, missing currency/basis/identity, malformed timestamp, future timestamp, or contradictory timestamps: validation error.
- Unknown fees, costs, FX or P&L are unknown; never default to zero.
- A gold stop/target is a strategy reference, not a fill, guaranteed warrant execution price, or EUR loss.
- No broker, order routing, automatic execution, warrant quote feed, scraping, or synthetic warrant valuation.

## Strategy registry

The registry records protected rule-reference groups without assigning invented strategy versions or management profiles:

- TREND_FOLLOWING_V1E: V1e-01 through V1e-08
- RANGE_BREAKOUT: R-01 through R-08
- MEAN_REVERSION: MR-CRV-01, MR-BE-01, MR-TR-01, MR-CD-01, MR-RA-01
- Charttechnik C remains its own strategy; no unrecorded child-rule identifiers are fabricated.

All four strategy identities remain PROVISIONAL; strategy_version and management_profile_id remain unset. Charttechnik C remains test-only and Mean Reversion remains backtest-only. No strategy producer is promoted to event production by this change.

## Scope of this implementation

Implemented as provider-neutral validation primitives in multi_strategy/gold_reference.py: exact Decimal parsing without float conversion; explicit provider/feed/instrument/currency/price-basis identity; source and ingestion timestamp validation; caller-supplied freshness policy; explicit stale status and decision eligibility; separate manual gold entry reference; complete/fresh/manual EUR snapshot gate and exact equity/high-water/drawdown calculation.

Not implemented because authoritative details are still absent: a live provider client or feed selection; a default freshness threshold; commodity unit, scaling, tick or precision; a private MANUAL_INPUT workbook/header/OAuth contract; event producer/reducer/Sheets transaction end-to-end connection; live strategy producer adapters; monetary permission wiring into C1–C7; any warrant quote or valuation.

## Verification boundary

Unit tests cover the new validation primitives and registry rule-reference mappings. These tests do not establish provider correctness, market data rights, live feed access, private Sheets connectivity, strategy performance, or production readiness. The existing CI workflow remains the authoritative full branch test runner.
