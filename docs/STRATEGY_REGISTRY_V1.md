# Strategy registry v1 – source inventory only

The registry records the four strategies found in the current GitHub branch. It does not import, alter or execute legacy strategy code.

| Provisional strategy ID | Existing implementation | Current source status |
|---|---|---|
| TREND_FOLLOWING_V1E | mini_daily_gold.py / backtest/backtest_v1e.py | Live logic remains inside the monolithic report module |
| RANGE_BREAKOUT | mini_daily_gold.py / backtest_range_ausbruch.py | Live logic remains inside the monolithic report module |
| CHARTTECHNIK_C_REVERSAL | test/Charttechnik/* / backtest/backtest_charttechnik_c.py | Isolated test and backtest candidate; no production entrypoint |
| MEAN_REVERSION | backtest_mean_reversion.py | Backtest candidate only; no production implementation identified |

## Important boundaries

- The four IDs are provisional technical names because the source handover does not define canonical strategy_id strings.
- strategy_version and management_profile_id remain unassigned. No strategy is therefore marked ready for event production.
- The current live implementations of V1e and Range-Ausbruch are separate implementations from their backtests; they must not be assumed equivalent.
- Charttechnik C is not imported wholesale into production. Migration must be function-by-function after forensic comparison.
- Mean Reversion remains a backtest-only candidate until a separate live producer is implemented and reviewed.
- Existing entry, stop, TP, cooldown, CRV, look-ahead and management rules are not changed by this registry.

Source blob SHAs are retained in code for reproducible provenance. They are source revisions, not strategy versions.

The registry is metadata-only. It does not expose a signal-generation API and must not be used to create EVENTS until each strategy ID, strategy version, management profile and producer adapter is explicitly reconciled.
