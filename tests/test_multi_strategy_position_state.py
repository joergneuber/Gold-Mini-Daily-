from __future__ import annotations

from dataclasses import replace

import pytest

from multi_strategy.position_state import (
    PositionReplayError,
    PositionState,
    apply_data_error,
    apply_fill,
    apply_stop_trigger,
    fill_totals,
)


def entry(state=None, *, event_id="fill-entry-1", quantity="2.00", price="4200.50", payload=None):
    return apply_fill(
        state or PositionState("position-1"),
        event_id=event_id,
        side="ENTRY",
        event_timestamp="2026-12-03T11:00:00Z",
        quantity=quantity,
        price=price,
        payload=payload or {"entry": "4200.50", "initial_stop": "4170.00", "strategy": "V1E"},
    )


def test_first_actual_entry_fill_creates_immutable_d1_snapshot():
    first = entry(quantity="1.00")
    snapshot = first.entry_snapshot
    second = apply_fill(
        first, event_id="fill-entry-2", side="ENTRY",
        event_timestamp="2026-12-03T11:05:00Z", quantity="1.00", price="4202.00",
        payload={"entry": "4202.00", "initial_stop": "4170.00", "strategy": "V1E"},
    )
    assert second.entry_snapshot == snapshot
    assert second.entry_snapshot.first_fill_event_id == "fill-entry-1"
    assert len(second.fills) == 2
    assert second.fills[0].event_id != second.fills[1].event_id


def test_identical_fill_retry_is_idempotent_but_conflicting_id_is_rejected():
    state = entry()
    same = apply_fill(
        state, event_id="fill-entry-1", side="ENTRY",
        event_timestamp="2026-12-03T11:00:00+00:00", quantity="2.0", price="4200.5",
        payload={"entry": "4200.50", "initial_stop": "4170.00", "strategy": "V1E"},
    )
    assert same == state
    with pytest.raises(PositionReplayError, match="reused"):
        apply_fill(
            state, event_id="fill-entry-1", side="ENTRY",
            event_timestamp="2026-12-03T11:00:00Z", quantity="3", price="4200.5",
            payload={"entry": "4200.50"},
        )


def test_stop_trigger_is_not_a_fill_and_data_error_does_not_close_position():
    state = entry()
    closing = apply_stop_trigger(state, event_id="stop-trigger-1")
    assert closing.lifecycle == "CLOSING"
    assert len(closing.fills) == 1
    unhealthy = apply_data_error(closing)
    assert unhealthy.lifecycle == "CLOSING"
    assert unhealthy.data_error
    assert len(unhealthy.fills) == 1


def test_partial_exit_remains_closing_until_actual_quantity_fully_exited():
    state = entry(quantity="2")
    state = apply_fill(
        state, event_id="fill-exit-1", side="EXIT",
        event_timestamp="2026-12-03T12:00:00Z", quantity="0.75", price="4190",
        payload={"reason": "manual_partial_exit"},
    )
    assert state.lifecycle == "CLOSING"
    assert fill_totals(state) == {"Q_filled_entry": "2", "Q_filled_exit": "0.75"}
    state = apply_fill(
        state, event_id="fill-exit-2", side="EXIT",
        event_timestamp="2026-12-03T12:05:00Z", quantity="1.25", price="4188",
        payload={"reason": "manual_final_exit"},
    )
    assert state.lifecycle == "CLOSED"
    assert fill_totals(state)["Q_filled_exit"] == "2"


def test_exit_cannot_exceed_actual_entry_fills_or_precede_entry():
    empty = PositionState("position-1")
    with pytest.raises(PositionReplayError, match="before an actual entry"):
        apply_fill(
            empty, event_id="exit-1", side="EXIT",
            event_timestamp="2026-12-03T12:00:00Z", quantity="1", price="4190", payload={},
        )
    state = entry(quantity="1")
    with pytest.raises(PositionReplayError, match="exceed"):
        apply_fill(
            state, event_id="exit-1", side="EXIT",
            event_timestamp="2026-12-03T12:00:00Z", quantity="1.01", price="4190", payload={},
        )


def test_closed_position_cannot_be_reopened_or_receive_another_trigger():
    state = entry(quantity="1")
    state = apply_fill(
        state, event_id="exit-1", side="EXIT",
        event_timestamp="2026-12-03T12:00:00Z", quantity="1", price="4190", payload={},
    )
    assert state.lifecycle == "CLOSED"
    with pytest.raises(PositionReplayError):
        apply_stop_trigger(state, event_id="stop-late")
    with pytest.raises(PositionReplayError):
        apply_fill(
            state, event_id="entry-late", side="ENTRY",
            event_timestamp="2026-12-03T12:01:00Z", quantity="1", price="4180", payload={},
        )


def test_fill_numeric_values_fail_closed_and_unknown_costs_are_not_zeroed():
    state = PositionState("position-1")
    with pytest.raises(PositionReplayError, match="exact decimal string"):
        apply_fill(
            state, event_id="fill-1", side="ENTRY",
            event_timestamp="2026-12-03T11:00:00Z", quantity=1.0, price="4200", payload={},
        )
    state = entry()
    assert "cost" not in state.fills[0].__dict__
    assert "fx" not in state.fills[0].__dict__


def test_fill_quantity_aggregation_does_not_round_to_default_decimal_context():
    quantity = "0.123456789012345678901234567890123456789"
    state = entry(quantity=quantity)
    state = apply_fill(
        state, event_id="exit-precise", side="EXIT",
        event_timestamp="2026-12-03T12:00:00Z",
        quantity=quantity, price="4190", payload={},
    )
    assert state.lifecycle == "CLOSED"
    totals = fill_totals(state)
    assert totals["Q_filled_entry"] == quantity
    assert totals["Q_filled_exit"] == quantity


def test_position_state_rejects_lifecycle_or_snapshot_inconsistency():
    with pytest.raises(PositionReplayError, match="lifecycle"):
        PositionState("position-1", lifecycle="DATA_ERROR")
    with pytest.raises(PositionReplayError, match="snapshot"):
        replace(PositionState("position-1"), entry_snapshot=object())


def test_exit_overfill_guard_does_not_round_away_a_high_precision_excess():
    quantity = "0.123456789012345678901234567890123456789"
    excess = "0.123456789012345678901234567890123456790"
    state = entry(quantity=quantity)
    with pytest.raises(PositionReplayError, match="exceed"):
        apply_fill(
            state, event_id="exit-overfill-precise", side="EXIT",
            event_timestamp="2026-12-03T12:00:00Z",
            quantity=excess, price="4190", payload={},
        )
