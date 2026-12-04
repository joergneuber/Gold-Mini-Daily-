# Gold underlying reference model – 2026-12-04

## Decision basis

The user buys an Optionsschein (warrant), but the Multi-Strategy system shall use the underlying gold price as its strategy and position-management reference. Example: the manual entry records a gold reference price of USD 3,765 at the time the warrant position is opened.

The warrant's own market price is not part of the strategy calculation or the automated data supply in this model.

## Responsibilities

### Multi-Strategy system

- Uses the gold underlying price series (XAUUSD / explicitly identified gold reference feed) for signal generation and position management.
- Stores the gold reference entry price for the position.
- Calculates strategy entry/stop/target levels in the same gold-price reference domain.
- Detects and reports strategy exit/management conditions from the gold reference price.
- Emits alerts only. It does not submit orders or execute warrant trades.
- Does not fetch, estimate, reconstruct, or substitute an Optionsschein price.

### Manual warrant handling

- The user independently selects and purchases the warrant.
- The user manually sells the warrant when acting on the system's exit alert.
- An optional warrant identifier such as WKN/ISIN may be stored as descriptive/manual reference metadata, but it is not required for price lookup and must not drive strategy calculations.
- Warrant quantity, purchase price, issuer terms, leverage, delta, spread, expiry and warrant valuation are outside the strategy engine unless separately and explicitly specified later.

## Data model implications

The system must distinguish these concepts:

| Concept | Meaning | Used by strategy engine |
|---|---|---|
| `underlying_instrument_id` | Explicit gold reference instrument/feed identity | Yes |
| `underlying_entry_price` | Gold price at the manual warrant entry | Yes |
| `underlying_price_currency` | Currency of the gold reference price (e.g. USD) | Yes |
| `warrant_reference` | Optional user-entered WKN/ISIN for identifying the manually held product | No |
| `warrant_entry_price` | Actual warrant purchase price, if the user later chooses to record it | No |
| `warrant_quantity` | Actual warrant quantity, if later recorded | No |
| `warrant_market_price` | Live warrant quote | No; no feed or dependency |

The field names above are conceptual contract terms, not a claim that matching production columns already exist. Existing event schemas and MANUAL_INPUT headers must be reconciled before implementation.

## Critical limitation: strategy risk versus warrant P&L

A gold-price stop/target is a strategy-level reference. It is not an exact warrant stop, warrant valuation, or euro P&L calculation.

Without the warrant's actual purchase price, quantity, product terms and subsequent market price, the system cannot reliably calculate:
- the warrant's current market value;
- actual or unrealized euro profit/loss;
- the euro loss at a gold-price stop;
- the warrant's effective leverage or sensitivity as it changes;
- issuer spread, financing, volatility or time-value effects.

Therefore reports and risk controls must label values clearly as underlying-price points/percentages or strategy-reference risk. They must not present them as warrant euro risk or actual account exposure.

If the existing C1–C7 portfolio controls require monetary exposure or account-level loss, those controls cannot be silently populated from the gold reference price alone. That gap must remain explicit until a separately approved manual monetary input model exists.

## Price source requirements

The strategy depends on a reliable gold underlying feed, not an Optionsschein feed. Every underlying observation used for decisions must retain:
- source/provider identity;
- source timestamp and ingestion timestamp;
- currency and price basis;
- freshness/age validation;
- explicit missing/stale/error state.

A missing or stale underlying price must not be replaced with a warrant quote, a previous value without a stale marker, or a guessed price. Strategy actions depending on an invalid observation must fail closed and produce a data-quality state/alert.

## Non-goals and safety boundaries

- No broker or trading-platform integration.
- No warrant quote scraping or quote-provider dependency.
- No automatic warrant order placement, modification or cancellation.
- No invented contract multiplier, lot size, tick size or precision.
- No claim that an underlying stop guarantees a specific warrant execution price or loss.
- `main` and the Classic production workflow remain untouched; development stays on `multi-strategy`.

## Implementation consequence

The next technical step is to model the position as a strategy position referenced to the gold underlying, with an optional manual warrant reference. Before connecting C1–C7 monetary portfolio limits, reconcile their risk-unit requirements with this distinction. Then implement the reducer/projections using underlying-price semantics without pretending to know warrant valuation.
