from multi_strategy.legacy_adapter import normalize_legacy_status


def test_v1e_entry_is_normalized_but_not_promoted_to_event_production():
    result = normalize_legacy_status(
        "TREND_FOLLOWING_V1E",
        {
            "status": "offen", "signal": "KAUF", "einstieg": 4200.5,
            "stop": 4175.0, "tp1": 4250.0, "tp2": 4300.0,
            "tp1_crv": 2.0, "tp2_crv": 3.0,
            "_alert_event": {"event": "ENTRY", "zeit": "2026-12-03T11:00:00Z"},
        },
    )
    assert result.status == "READY"
    assert result.direction == "LONG"
    assert result.action == "ENTRY"
    assert result.source_timestamp_utc == "2026-12-03T11:00:00.000000Z"
    assert result.price_representation == "LEGACY_NUMERIC"
    assert not result.production_eligible
    assert any("decimal-string" in reason for reason in result.reasons)


def test_range_prepare_is_not_misrepresented_as_an_entry():
    result = normalize_legacy_status(
        "RANGE_BREAKOUT",
        {
            "status": "keine_position", "signal": "KEIN_SIGNAL",
            "_alert_event": {
                "event": "PREPARE", "zeit": "2026-12-03T12:00:00+01:00",
                "einstieg": 4200.0, "stop": 4170.0, "tp1": 4260.0, "tp2": 4290.0,
            },
        },
    )
    assert result.status == "NO_SETUP"
    assert result.direction == "NONE"
    assert result.action == "PREPARE"
    assert result.source_timestamp_utc == "2026-12-03T11:00:00.000000Z"


def test_legacy_exit_uses_the_alert_event_not_the_last_trade_summary():
    result = normalize_legacy_status(
        "RANGE_BREAKOUT",
        {
            "status": "keine_position", "signal": "VERKAUF",
            "letzter_trade": {"ergebnis_pct": -1.0},
            "_alert_event": {
                "event": "STOP", "zeit": "2026-12-03T11:00:00Z",
                "einstieg": 4200.0, "stop": 4170.0, "tp1": 4260.0, "tp2": 4290.0,
            },
        },
    )
    assert result.status == "READY"
    assert result.action == "EXIT"
    assert result.stop == 4170.0


def test_no_data_and_unknown_legacy_status_fail_closed():
    no_data = normalize_legacy_status("TREND_FOLLOWING_V1E", {"status": "keine_daten"})
    unknown = normalize_legacy_status("TREND_FOLLOWING_V1E", {"status": "mystery", "signal": "BUY"})
    assert no_data.status == "DATA_ERROR"
    assert unknown.status == "DATA_ERROR"


def test_test_only_and_backtest_only_strategies_are_blocked():
    for strategy_id in ("CHARTTECHNIK_C_REVERSAL", "MEAN_REVERSION"):
        result = normalize_legacy_status(strategy_id, {"status": "offen", "signal": "KAUF"})
        assert result.status == "BLOCKED"
        assert result.direction == "NONE"
        assert not result.production_eligible


def test_missing_source_timestamp_is_explicitly_a_readiness_blocker():
    result = normalize_legacy_status(
        "TREND_FOLLOWING_V1E",
        {"status": "offen", "signal": "HALTEN", "einstieg": 4200.0, "stop": 4170.0},
    )
    assert result.status == "READY"
    assert result.source_timestamp_utc is None
    assert any("timestamp is missing" in reason for reason in result.reasons)


def test_unhashable_legacy_signal_fails_closed_without_type_error():
    for malformed_signal in (["KAUF"], {"signal": "KAUF"}, 17):
        result = normalize_legacy_status(
            "TREND_FOLLOWING_V1E",
            {"status": "offen", "signal": malformed_signal},
        )
        assert result.status == "DATA_ERROR"
        assert result.action == "NONE"
        assert result.source_signal is None


def test_snapshot_timestamp_never_substitutes_for_missing_source_event_time():
    result = normalize_legacy_status(
        "TREND_FOLLOWING_V1E",
        {
            "status": "offen", "signal": "HALTEN",
            "_alert_event": {"event": "TP1", "zeit": "not-a-timestamp"},
        },
        snapshot_timestamp_utc="2026-12-03T12:00:00+01:00",
    )
    assert result.source_timestamp_utc is None
    assert result.snapshot_timestamp_utc == "2026-12-03T11:00:00.000000Z"
    assert any("timestamp is missing" in reason for reason in result.reasons)
