from __future__ import annotations

import pytest

from multi_strategy.event_replay import EventReplayError, prepare_manual_event_replay
from multi_strategy.identifiers import manual_event_id


def event(*, ordinal=0, timestamp="2026-12-03T11:00:00Z", quantity="1.0", ingest="2026-12-03T11:01:00Z"):
    identity = {
        "schema_version": "event-v1",
        "manual_input_id": "manual-001",
        "event_type": "FILL_EVENT",
        "event_timestamp": timestamp,
        "event_ordinal": ordinal,
        "scope": {"instrument_id": "GOLD", "strategy_id": "TREND_FOLLOWING_V1E"},
        "payload": {"quantity": quantity, "price": "4200.50"},
    }
    return {
        **identity,
        "event_id": manual_event_id(**identity),
        "source": "manual_entry",
        "ingest_timestamp": ingest,
    }


ALLOWLIST = {"event-v1": {"FILL_EVENT"}}


def test_replay_orders_events_by_business_time_not_input_order():
    late = event(ordinal=1, timestamp="2026-12-03T11:02:00Z")
    early = event(ordinal=0, timestamp="2026-12-03T11:00:00Z")
    result = prepare_manual_event_replay([late, early], supported_event_types_by_schema=ALLOWLIST)
    assert [item["event_id"] for item in result["events"]] == [early["event_id"], late["event_id"]]
    assert result["event_count"] == 2
    assert result["duplicate_count"] == 0


def test_replay_collapses_exact_business_retry_even_if_ingest_time_changed():
    original = event(ingest="2026-12-03T12:00:00Z")
    earlier_retry = {**original, "ingest_timestamp": "2026-12-03T11:01:00Z"}
    forward = prepare_manual_event_replay(
        [original, earlier_retry], supported_event_types_by_schema=ALLOWLIST,
    )
    reverse = prepare_manual_event_replay(
        [earlier_retry, original], supported_event_types_by_schema=ALLOWLIST,
    )
    assert forward["event_count"] == 1
    assert forward["duplicate_count"] == 1
    assert forward["duplicate_event_ids"] == [original["event_id"]]
    assert forward["events"] == reverse["events"]
    assert forward["events"][0]["ingest_timestamp"] == "2026-12-03T11:01:00.000000Z"
    assert forward["duplicate_event_ids"] == reverse["duplicate_event_ids"]
    assert forward["event_log_sha256"] == reverse["event_log_sha256"]


def test_replay_rejects_reused_event_id_with_changed_business_content():
    original = event()
    changed = {**original, "payload": {"quantity": "2.0", "price": "4200.50"}}
    with pytest.raises(EventReplayError, match="invalid event envelope"):
        prepare_manual_event_replay([original, changed], supported_event_types_by_schema=ALLOWLIST)


def test_replay_rejects_unknown_schema_and_missing_allowlist():
    with pytest.raises(EventReplayError, match="schema version"):
        prepare_manual_event_replay(
            [event()], supported_event_types_by_schema={"event-v2": {"FILL_EVENT"}},
        )
    with pytest.raises(EventReplayError, match="allowlist mapping"):
        prepare_manual_event_replay([event()], supported_event_types_by_schema={})


def test_replay_hash_is_independent_of_input_order():
    first = event(ordinal=0, timestamp="2026-12-03T11:00:00Z")
    second = event(ordinal=1, timestamp="2026-12-03T11:01:00Z")
    left = prepare_manual_event_replay([first, second], supported_event_types_by_schema=ALLOWLIST)
    right = prepare_manual_event_replay([second, first], supported_event_types_by_schema=ALLOWLIST)
    assert left["event_log_sha256"] == right["event_log_sha256"]
