from __future__ import annotations

import pytest

from multi_strategy.strategy_registry import (
    ImplementationState, get_strategy, list_strategies,
)


def test_registry_maps_exactly_four_existing_strategy_sources():
    strategies = list_strategies()
    assert [item.strategy_id for item in strategies] == [
        "TREND_FOLLOWING_V1E", "RANGE_BREAKOUT",
        "CHARTTECHNIK_C_REVERSAL", "MEAN_REVERSION",
    ]
    assert len({item.strategy_id for item in strategies}) == 4
    for item in strategies:
        assert item.source_paths
        assert len(item.source_paths) == len(item.source_blob_shas)
        assert all(len(sha) == 40 for sha in item.source_blob_shas)
        assert item.strategy_version is None
        assert item.management_profile_id is None
        assert item.identity_status == "PROVISIONAL"
        assert not item.ready_for_event_production


def test_registry_does_not_promote_backtest_or_test_logic_to_live():
    by_id = {item.strategy_id: item for item in list_strategies()}
    assert by_id["TREND_FOLLOWING_V1E"].implementation_state is ImplementationState.LIVE_MONOLITHIC
    assert by_id["RANGE_BREAKOUT"].implementation_state is ImplementationState.LIVE_MONOLITHIC
    assert by_id["CHARTTECHNIK_C_REVERSAL"].implementation_state is ImplementationState.TEST_ONLY
    assert by_id["MEAN_REVERSION"].implementation_state is ImplementationState.BACKTEST_ONLY
    assert by_id["CHARTTECHNIK_C_REVERSAL"].live_entrypoint is None
    assert by_id["MEAN_REVERSION"].live_entrypoint is None


def test_registry_preserves_rule_reference_groups_without_approving_producers():
    by_id = {item.strategy_id: item for item in list_strategies()}
    assert by_id["TREND_FOLLOWING_V1E"].rule_ids == tuple(f"V1e-{i:02d}" for i in range(1, 9))
    assert by_id["RANGE_BREAKOUT"].rule_ids == tuple(f"R-{i:02d}" for i in range(1, 9))
    assert by_id["MEAN_REVERSION"].rule_ids == (
        "MR-CRV-01", "MR-BE-01", "MR-TR-01", "MR-CD-01", "MR-RA-01")
    assert all(not item.ready_for_event_production for item in by_id.values())


def test_registry_lookup_rejects_unknown_ids_without_echoing_input():
    with pytest.raises(KeyError, match="unknown strategy_id"):
        get_strategy("NOT_A_STRATEGY")
