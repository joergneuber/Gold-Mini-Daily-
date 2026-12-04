"""Provisional inventory of the four existing Gold strategy implementations.

This registry does not import or execute the legacy strategy modules. It is a
source map for adapter work, not a declaration that all four strategies are
ready for live signal production.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class ImplementationState(str, Enum):
    LIVE_MONOLITHIC = "LIVE_MONOLITHIC"
    TEST_ONLY = "TEST_ONLY"
    BACKTEST_ONLY = "BACKTEST_ONLY"


@dataclass(frozen=True)
class StrategyDefinition:
    strategy_id: str
    display_name: str
    implementation_state: ImplementationState
    source_paths: tuple[str, ...]
    live_entrypoint: str | None
    research_entrypoint: str
    source_blob_shas: tuple[str, ...]
    rule_ids: tuple[str, ...] = ()
    strategy_version: str | None = None
    management_profile_id: str | None = None
    identity_status: str = "PROVISIONAL"

    @property
    def ready_for_event_production(self) -> bool:
        return bool(
            self.identity_status == "APPROVED"
            and self.strategy_version
            and self.management_profile_id
            and self.live_entrypoint
        )


STRATEGIES: tuple[StrategyDefinition, ...] = (
    StrategyDefinition(
        strategy_id="TREND_FOLLOWING_V1E",
        display_name="Trendfolge (V1e)",
        implementation_state=ImplementationState.LIVE_MONOLITHIC,
        source_paths=("mini_daily_gold.py", "backtest/backtest_v1e.py"),
        live_entrypoint="mini_daily_gold.py:berechne_positionstrading_status",
        research_entrypoint="backtest/backtest_v1e.py:backtest",
        source_blob_shas=(
            "a99cf68d98fd609562c9aee1b43095e61f58bbdb",
            "1d8e26f484201b934e399904bac9ca6fd248e6bd",
        ),
        rule_ids=tuple(f"V1e-{index:02d}" for index in range(1, 9)),
    ),
    StrategyDefinition(
        strategy_id="RANGE_BREAKOUT",
        display_name="Range-Ausbruch",
        implementation_state=ImplementationState.LIVE_MONOLITHIC,
        source_paths=("mini_daily_gold.py", "backtest_range_ausbruch.py"),
        live_entrypoint="mini_daily_gold.py:berechne_range_ausbruch_status",
        research_entrypoint="backtest_range_ausbruch.py:backtest",
        source_blob_shas=(
            "a99cf68d98fd609562c9aee1b43095e61f58bbdb",
            "1328ce22c71e93f199c361c8b7956cd048379cfa",
        ),
        rule_ids=tuple(f"R-{index:02d}" for index in range(1, 9)),
    ),
    StrategyDefinition(
        strategy_id="CHARTTECHNIK_C_REVERSAL",
        display_name="Trendwende / Reversal – Charttechnik C",
        implementation_state=ImplementationState.TEST_ONLY,
        source_paths=(
            "test/Charttechnik/mini_daily_gold.py",
            "test/Charttechnik/run_charttechnik_test.py",
            "test/test_charttechnik_c_rules.py",
            "backtest/backtest_charttechnik_c.py",
        ),
        live_entrypoint=None,
        research_entrypoint="backtest/backtest_charttechnik_c.py:historische_signale",
        source_blob_shas=(
            "c3a826a2b60028fa3ce45c529db39fdba69e2ae6",
            "69be51ae353b83f86bfef7dc90fc250d838aedfa",
            "3558fc15e92c97653e7842a1277478fe6fac1f67",
            "2f7d8e8cea68a63f413a6df7e48498fd7ba351de",
        ),
    ),
    StrategyDefinition(
        strategy_id="MEAN_REVERSION",
        display_name="Range / Mean Reversion",
        implementation_state=ImplementationState.BACKTEST_ONLY,
        source_paths=("backtest_mean_reversion.py",),
        live_entrypoint=None,
        research_entrypoint="backtest_mean_reversion.py:backtest",
        source_blob_shas=("691ec9df46b2dee0826d20092ad2807f8b2a87b5",),
        rule_ids=("MR-CRV-01", "MR-BE-01", "MR-TR-01", "MR-CD-01", "MR-RA-01"),
    ),
)

_STRATEGY_BY_ID = {strategy.strategy_id: strategy for strategy in STRATEGIES}


def list_strategies() -> tuple[StrategyDefinition, ...]:
    return STRATEGIES


def get_strategy(strategy_id: str) -> StrategyDefinition:
    if not isinstance(strategy_id, str) or strategy_id not in _STRATEGY_BY_ID:
        raise KeyError("unknown strategy_id")
    return _STRATEGY_BY_ID[strategy_id]
