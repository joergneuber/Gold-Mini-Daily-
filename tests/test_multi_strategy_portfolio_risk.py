from __future__ import annotations

import pytest

from multi_strategy.portfolio_risk import (
    DrawdownState,
    PortfolioRiskError,
    RiskCandidate,
    RiskPeriod,
    RiskPosition,
    evaluate_signal_batch,
    risk_eur,
    update_drawdown_state,
    validate_risk_period,
)


def candidate(signal, instrument="GOLD", direction="LONG", risk="1.0", strategy="V1E"):
    return RiskCandidate(signal, strategy, instrument, direction, risk)


def position(pid, instrument="GOLD", direction="LONG", risk="1.0", lifecycle="OPEN"):
    return RiskPosition(pid, "V1E", instrument, direction, risk, lifecycle)


def test_c1_strategy_positions_share_one_aggregate_risk_budget():
    result = evaluate_signal_batch(
        [position("p1", risk="1.25")],
        [candidate("s1", risk="0.5", strategy="RANGE"), candidate("s2", risk="0.5", strategy="MEAN_REVERSION")],
    )
    assert [item.status for item in result] == ["CONFLICT", "CONFLICT"]
    assert all("atomic candidate batch" in item.reason for item in result)


def test_c2_budget_at_exact_limit_is_permitted_and_closing_still_consumes_risk():
    result = evaluate_signal_batch(
        [position("p1", risk="1.0", lifecycle="CLOSING")],
        [candidate("s1", risk="1.0")],
    )
    assert result[0].status == "PERMITTED"


def test_c3_hedge_blocker_is_instrument_wide_and_never_closes_existing_position():
    existing = position("p1", instrument="GOLD", direction="LONG")
    result = evaluate_signal_batch(
        [existing],
        [candidate("short", instrument="GOLD", direction="SHORT", risk="0.25"),
         candidate("other", instrument="SILVER", direction="SHORT", risk="0.25")],
    )
    assert result[0].status == "CONFLICT"
    assert "hedge blocker" in result[0].reason
    assert result[1].status == "PERMITTED"
    assert existing.lifecycle == "OPEN"


def test_c5_simultaneous_candidates_are_atomic_without_priority_or_size_down():
    result = evaluate_signal_batch(
        [],
        [candidate("first", instrument="GOLD", risk="1.1"),
         candidate("second", instrument="SILVER", risk="1.1")],
    )
    assert [item.status for item in result] == ["CONFLICT", "CONFLICT"]


def test_c7_lockout_at_ten_percent_and_unlock_only_after_two_clean_cycles():
    state = update_drawdown_state(
        DrawdownState(), peak_equity="100", current_equity="90",
        cycle_complete=True, data_error=False,
    )
    assert state.locked
    state = update_drawdown_state(
        state, peak_equity="100", current_equity="95",
        cycle_complete=True, data_error=False,
    )
    assert state.locked and state.qualifying_clean_cycles == 1
    state = update_drawdown_state(
        state, peak_equity="100", current_equity="95",
        cycle_complete=True, data_error=True,
    )
    assert state.locked and state.qualifying_clean_cycles == 0
    state = update_drawdown_state(
        state, peak_equity="100", current_equity="95",
        cycle_complete=True, data_error=False,
    )
    assert state.locked
    state = update_drawdown_state(
        state, peak_equity="100", current_equity="95",
        cycle_complete=True, data_error=False,
    )
    assert not state.locked


def test_c7_data_error_does_not_count_and_more_than_five_percent_stays_locked():
    state = DrawdownState(locked=True, qualifying_clean_cycles=1)
    state = update_drawdown_state(
        state, peak_equity="100", current_equity="94",
        cycle_complete=True, data_error=False,
    )
    assert state.locked and state.qualifying_clean_cycles == 0
    state = update_drawdown_state(
        state, peak_equity="100", current_equity="95",
        cycle_complete=False, data_error=False,
    )
    assert state.locked and state.qualifying_clean_cycles == 0


def test_c6_one_r_euro_value_is_fixed_for_the_calendar_period():
    period = validate_risk_period(None, RiskPeriod("2026-12", "125.00"))
    assert risk_eur("1.5", period) == "187.5"
    assert validate_risk_period(period, RiskPeriod("2026-12", "125")) == period
    with pytest.raises(PortfolioRiskError, match="immutable"):
        validate_risk_period(period, RiskPeriod("2026-12", "130"))


def test_invalid_or_binary_float_risk_inputs_fail_closed():
    with pytest.raises(PortfolioRiskError):
        evaluate_signal_batch([], [candidate("s1", risk=1.0)])
    with pytest.raises(PortfolioRiskError):
        update_drawdown_state(
            DrawdownState(), peak_equity=100.0, current_equity="95",
            cycle_complete=True, data_error=False,
        )


def test_c7_data_error_invalidates_prior_clean_cycle_even_before_cycle_completion():
    state = DrawdownState(locked=True, qualifying_clean_cycles=1)
    state = update_drawdown_state(
        state, peak_equity="100", current_equity="95",
        cycle_complete=False, data_error=True,
    )
    assert state.locked and state.qualifying_clean_cycles == 0


def test_portfolio_rejects_malformed_existing_position_and_lock_flag():
    with pytest.raises(PortfolioRiskError, match="position IDs"):
        evaluate_signal_batch(
            [RiskPosition("", "V1E", "GOLD", "LONG", "1", "OPEN")], [],
        )
    with pytest.raises(PortfolioRiskError, match="boolean"):
        evaluate_signal_batch([], [candidate("s1")], portfolio_locked="false")


def test_c6_rejects_non_calendar_period_keys():
    with pytest.raises(PortfolioRiskError, match="YYYY-MM"):
        validate_risk_period(None, RiskPeriod("2026-Q4", "125"))


def test_c7_requires_peak_equity_to_be_an_authoritative_high_water_mark():
    with pytest.raises(PortfolioRiskError, match="high-water mark"):
        update_drawdown_state(
            DrawdownState(), peak_equity="95", current_equity="100",
            cycle_complete=True, data_error=False,
        )


def test_portfolio_rejects_duplicate_position_ids_and_unhashable_candidate_ids():
    with pytest.raises(PortfolioRiskError, match="unique"):
        evaluate_signal_batch(
            [position("duplicate"), position("duplicate", instrument="SILVER")], [],
        )
    with pytest.raises(PortfolioRiskError, match="signal IDs"):
        evaluate_signal_batch([], [RiskCandidate(["bad"], "V1E", "GOLD", "LONG", "1")])


def test_c2_budget_comparison_preserves_high_precision_risk_values():
    result = evaluate_signal_batch(
        [position("p1", risk="1.999999999999999999999999999999")],
        [candidate("s1", risk="0.000000000000000000000000000002")],
    )
    assert result[0].status == "CONFLICT"


def test_risk_euro_conversion_rejects_unvalidated_period_type():
    with pytest.raises(PortfolioRiskError):
        risk_eur("1", object())


def test_c7_locked_portfolio_blocks_all_new_candidates_without_mutating_positions():
    existing = position("p1", risk="0.5")
    result = evaluate_signal_batch(
        [existing],
        [candidate("s1", instrument="SILVER", risk="0.25"),
         candidate("s2", instrument="PLATINUM", risk="0.25")],
        portfolio_locked=True,
    )
    assert [item.status for item in result] == ["CONFLICT", "CONFLICT"]
    assert all("C7" in item.reason for item in result)
    assert existing.lifecycle == "OPEN"


def test_c3_simultaneous_opposite_candidates_conflict_without_priority():
    result = evaluate_signal_batch(
        [],
        [candidate("long", instrument="GOLD", direction="LONG", risk="0.5"),
         candidate("short", instrument="GOLD", direction="SHORT", risk="0.5")],
    )
    assert [item.status for item in result] == ["CONFLICT", "CONFLICT"]


def test_c4_risk_candidate_is_never_automatically_resized():
    requested = candidate("s1", risk="1.25")
    result = evaluate_signal_batch([], [requested])
    assert result[0].status == "PERMITTED"
    assert requested.initial_risk_r == "1.25"
