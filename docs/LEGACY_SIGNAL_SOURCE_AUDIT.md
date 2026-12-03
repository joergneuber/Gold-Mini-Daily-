# Legacy strategy source audit – Multi-Strategy branch

Audit type: static source review only. No production strategy code was changed and no backtests were run.

Reviewed source snapshot:
- mini_daily_gold.py blob a99cf68d98fd609562c9aee1b43095e61f58bbdb
- gold_trade_alerts.yml blob c490acb5eab20622b0426422ea696c159e379458
- send_trade_alerts.py blob 78d3b8f587d7f4e8d9f8291aac26051badef5689
- Charttechnik C backtest blob 2f7d8e8cea68a63f413a6df7e48498fd7ba351de
- Mean Reversion backtest blob 691ec9df46b2dee0826d20092ad2807f8b2a87b5

## Findings

### 1. Trendfolge V1e is a replayed simulation, not a persistent trade ledger

- Live status function: mini_daily_gold.py, line 3290.
- It reloads daily history from POSITIONSTRADING_START (2019-01-01) and replays the strategy on every call.
- It returns a current summary and at most one current _alert_event. It does not expose a persistent trade_id or a complete event stream.
- SIGNAL_NEUSTART_DATUM at line 59 filters simulated positions opened before 2026-08-05 from the displayed open-position state. It also suppresses earlier completed trades from the displayed last-trade field. This is a display reset assumption, not broker-confirmed position state.
- The cooldown assignment at line 3374 uses pd.Timedelta(days=POSITIONSTRADING_COOLDOWN_TAGE), although the function documentation describes three trading days. This is a calendar-day implementation/documentation mismatch that must be resolved before management-state migration.

### 2. Range-Ausbruch has a separate preview/target path

- Live status function: mini_daily_gold.py, line 3522.
- It fetches its own 1h history. daily_lang is optional.
- gold_trade_alerts.yml line 44 calls berechne_range_ausbruch_status() without daily_lang. Therefore the scheduled alert workflow does not pass the daily structural context into this function.
- The actual entry path calls bestimme_strukturelle_tps with the hourly history and the optional daily history.
- The no-position preview at mini_daily_gold.py line 3656 instead calculates TP1/TP2 directly as 2R/3R. A PREPARE alert can therefore show preview targets that differ from the structural targets later selected at entry.
- send_trade_alerts.py lines 89–93 describes Range TP1 as a 1h resistance from 1R and TP2 from 3R. That mail text is not a faithful description of the current function's structural-target selection plus fallback behavior.

### 3. Legacy alert IDs are not the D3/D4 event identity contract

- Legacy event serialization is in mini_daily_gold.py, line 3691.
- PREPARE event IDs at lines 3708–3711 are composed from system, event type, entry price and stop price; the timestamp is not part of this key. Repeated occurrences at identical levels can therefore reuse an ID.
- Other legacy event IDs at line 3714 use system, event type and event timestamp, but still do not identify a persistent trade.
- These IDs are generated for trade_alerts.json and the alert-state cache. They must not be silently reused as the new D3/D4 event_id.
- trade_alerts.json is rewritten on each run and contains only the currently exposed event(s). It is not an append-only event ledger.

### 4. The other two strategies are not production signal sources

- Charttechnik C is currently represented by isolated test/backtest files; the registry has no production entrypoint for it.
- Mean Reversion is represented by backtest_mean_reversion.py and has no production entrypoint in the reviewed branch.
- Their research code must not be promoted to production by merely importing the backtest functions.

## Consequences for the Sheets state engine

1. Keep all existing strategy code unchanged during the state-foundation phase.
2. Treat V1e and Range outputs as legacy observations only; do not treat them as authoritative position state or as a complete event stream.
3. Build explicit adapters that preserve the strategy-specific entry, stop, TP, cooldown and management semantics.
4. Reconcile the V1e calendar-day/trading-day cooldown mismatch and the Range PREPARE target mismatch before production integration.
5. Define source-bar timestamps, strategy versions, management profiles and D3 event identity before generating EVENTS rows.
6. Keep Charttechnik C and Mean Reversion BLOCKED for live event production until separate live producers pass their own rule and regression audits.

## Scope limits

- No production code, existing workflows or main-branch files were changed by this audit.
- No new backtests were started.
- Findings are static code observations from the listed GitHub blob revisions; they are not a claim that the trading rules themselves have been re-approved.
