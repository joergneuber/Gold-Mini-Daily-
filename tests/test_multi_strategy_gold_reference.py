from __future__ import annotations

import pytest

from multi_strategy.gold_reference import (
    GoldPriceObservation, GoldReferenceError, ManualGoldEntryReference,
    MonetaryRiskSnapshot, validate_gold_price_observation,
    validate_manual_gold_entry, validate_monetary_risk_snapshot,
)

NOW = "2026-12-04T20:00:00Z"


def observation(**changes):
    values = dict(
        provider="provider-x", feed_id="gold-feed-x",
        instrument_id="XAUUSD-reference", price="3765.1200",
        currency="USD", price_basis="provider-defined spot reference",
        source_timestamp="2026-12-04T19:59:30Z",
        ingestion_timestamp="2026-12-04T19:59:31Z",
    )
    values.update(changes)
    return GoldPriceObservation(**values)


def snapshot(**changes):
    values = dict(
        period_key="2026-12", one_r_eur="100.00",
        initial_equity_eur="10000.00", realized_pnl_eur="125.50",
        unrealized_pnl_eur="-25.25", prior_high_water_mark_eur="10100.00",
        as_of_timestamp="2026-12-04T19:59:00Z",
    )
    values.update(changes)
    return MonetaryRiskSnapshot(**values)


def test_fresh_gold_price_is_exact_and_decision_eligible():
    result = validate_gold_price_observation(observation(), now_utc=NOW, max_age_seconds=60)
    assert result.status == "FRESH" and result.decision_eligible
    assert result.price == "3765.12" and result.currency == "USD"
    assert result.age_seconds == 30
    assert result.source_timestamp_utc == "2026-12-04T19:59:30.000000Z"


def test_fractional_second_overrun_is_stale_not_rounded_down():
    result = validate_gold_price_observation(
        observation(source_timestamp="2026-12-04T19:58:59.500000Z",
                    ingestion_timestamp="2026-12-04T19:59:00Z"),
        now_utc=NOW, max_age_seconds=60)
    assert result.age_seconds == 60 and result.status == "STALE"
    assert not result.decision_eligible


def test_stale_gold_price_is_preserved_but_not_eligible():
    result = validate_gold_price_observation(
        observation(source_timestamp="2026-12-04T19:55:00Z",
                    ingestion_timestamp="2026-12-04T19:55:01Z"),
        now_utc=NOW, max_age_seconds=60)
    assert result.status == "STALE" and not result.decision_eligible
    assert result.price == "3765.12"


@pytest.mark.parametrize("changes", [
    {"price": 3765.12}, {"price": "NaN"}, {"price": "0"},
    {"currency": "usd"}, {"feed_id": ""},
    {"source_timestamp": "2026-12-04T19:59:30"},
    {"ingestion_timestamp": "2026-12-04T19:59:00Z"},
    {"source_timestamp": "2026-12-04T20:01:00Z"},
])
def test_invalid_gold_observations_fail_closed(changes):
    with pytest.raises(GoldReferenceError):
        validate_gold_price_observation(observation(**changes), now_utc=NOW, max_age_seconds=60)


def test_freshness_limit_must_be_explicit_and_positive():
    for value in (None, 0, -1, True, 1.5):
        with pytest.raises(GoldReferenceError):
            validate_gold_price_observation(observation(), now_utc=NOW, max_age_seconds=value)


def test_manual_gold_entry_is_distinct_and_exact():
    result = validate_manual_gold_entry(ManualGoldEntryReference(
        "manual-1", "XAUUSD-reference", "3765.000", "USD",
        "user-recorded gold reference", "2026-12-04T19:00:00+01:00"))
    assert result.price == "3765"
    assert result.captured_at == "2026-12-04T18:00:00.000000Z"


@pytest.mark.parametrize("price", [0, "0", "NaN", 3765.0, ""])
def test_manual_gold_entry_rejects_invalid_price(price):
    with pytest.raises(GoldReferenceError):
        validate_manual_gold_entry(ManualGoldEntryReference(
            "manual-1", "XAUUSD-reference", price, "USD", "basis",
            "2026-12-04T19:00:00Z"))


def test_complete_fresh_manual_eur_snapshot_is_ready():
    result = validate_monetary_risk_snapshot(snapshot(), now_utc=NOW, max_age_seconds=120)
    assert result.status == "READY" and result.one_r_eur == "100"
    assert result.equity_eur == "10100.25"
    assert result.high_water_mark_eur == "10100.25" and result.drawdown_pct == "0"


def test_monetary_snapshot_requires_all_values_as_exact_decimal_strings():
    for field in ("one_r_eur", "initial_equity_eur", "realized_pnl_eur",
                  "unrealized_pnl_eur", "prior_high_water_mark_eur"):
        with pytest.raises(GoldReferenceError):
            validate_monetary_risk_snapshot(snapshot(**{field: None}),
                                             now_utc=NOW, max_age_seconds=120)


@pytest.mark.parametrize("changes", [
    {"one_r_eur": "0"}, {"initial_equity_eur": "-1"},
    {"realized_pnl_eur": "NaN"}, {"unrealized_pnl_eur": 0.0},
    {"prior_high_water_mark_eur": "0"}, {"period_key": "2026-Q4"},
    {"source": "BROKER_AUTO"}, {"as_of_timestamp": "2026-12-04T21:00:00Z"},
])
def test_implausible_monetary_snapshot_fails_closed(changes):
    with pytest.raises(GoldReferenceError):
        validate_monetary_risk_snapshot(snapshot(**changes), now_utc=NOW, max_age_seconds=120)


def test_stale_monetary_snapshot_fails_closed():
    with pytest.raises(GoldReferenceError, match="stale"):
        validate_monetary_risk_snapshot(
            snapshot(as_of_timestamp="2026-12-04T19:00:00Z"),
            now_utc=NOW, max_age_seconds=60)


def test_nonpositive_computed_equity_fails_closed():
    with pytest.raises(GoldReferenceError, match="equity"):
        validate_monetary_risk_snapshot(
            snapshot(initial_equity_eur="100", realized_pnl_eur="-100",
                     unrealized_pnl_eur="-1"),
            now_utc=NOW, max_age_seconds=120)


def test_monetary_freshness_policy_is_explicit():
    with pytest.raises(GoldReferenceError):
        validate_monetary_risk_snapshot(snapshot(), now_utc=NOW, max_age_seconds=0)
