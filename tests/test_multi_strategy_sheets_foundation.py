from __future__ import annotations

from decimal import Decimal
from pathlib import Path
import re

import pytest

from multi_strategy.identifiers import (
    canonical_json_bytes,
    redacted_payload_and_hash,
    stable_transaction_id,
    manual_event_id,
)
from multi_strategy.schemas import (
    SchemaValidationError,
    manual_input_fields_from_headers,
    parse_decimal_string,
    parse_explicit_timestamp,
    validate_event_envelope,
    validate_manual_input,
)
from multi_strategy.sheets_client import SheetsApiError, SheetsClient
from multi_strategy.sheets_layout import REQUIRED_TABS, inspect_layout, require_valid_layout


def test_timestamp_requires_timezone_and_normalizes_to_utc():
    assert parse_explicit_timestamp("2026-12-03T12:00:00+01:00", "event_timestamp") == "2026-12-03T11:00:00.000000Z"
    with pytest.raises(SchemaValidationError):
        parse_explicit_timestamp("2026-12-03T12:00:00", "event_timestamp")


def test_decimal_parser_accepts_exact_string_only():
    assert parse_decimal_string("123.4500", "price") == Decimal("123.4500")
    for value in (123.45, "NaN", "Infinity", "-Infinity", "not-a-number"):
        with pytest.raises(SchemaValidationError):
            parse_decimal_string(value, "price")


def test_manual_input_requires_stable_id_submitted_status_and_hash():
    row = {"manual_input_id": "manual-2026-12-03-001", "status": "SUBMITTED", "strategy_id": "V1E", "quantity": "1.25"}
    result = validate_manual_input(row, input_fields=["strategy_id", "quantity"])
    assert result["manual_input_id"] == "manual-2026-12-03-001"
    assert len(result["snapshot_hash"]) == 64
    assert result["payload"] == {"strategy_id": "V1E", "quantity": "1.25"}
    for changed in (
        {**row, "manual_input_id": ""},
        {**row, "status": "DRAFT"},
        {**row, "snapshot_hash": "bad"},
    ):
        with pytest.raises((ValueError, SchemaValidationError)):
            validate_manual_input(changed, input_fields=["strategy_id", "quantity"])


def test_event_envelope_keeps_identity_roles_separate_and_normalizes_time():
    identity_args = {
        "schema_version": "event-v1",
        "manual_input_id": "manual-001",
        "event_type": "FILL_EVENT",
        "event_timestamp": "2026-12-03T11:00:00.000000Z",
        "event_ordinal": 0,
        "scope": {"instrument_id": "GOLD", "strategy_id": "TREND_FOLLOWING_V1E", "client_secret": "scope-secret"},
        "payload": {"quantity": "1.25", "price": "4200.50", "api_key": "do-not-store"},
    }
    event = {
        **identity_args,
        "event_id": manual_event_id(**identity_args),
        "event_timestamp": "2026-12-03T12:00:00+01:00",
        "ingest_timestamp": "2026-12-03T11:05:00Z",
        "source": "manual_entry",
        "manual_execution_ref": "receipt-123",
        "authorization": "top-level-secret",
    }
    validated = validate_event_envelope(event, supported_event_types={"FILL_EVENT"})
    assert validated["event_timestamp"] == "2026-12-03T11:00:00.000000Z"
    assert validated["event_id"] == manual_event_id(**identity_args)
    assert validated["manual_input_id"] == "manual-001"
    assert validated["payload"]["price"] == "4200.50"
    assert validated["payload"]["api_key"] == "[REDACTED]"
    assert validated["scope"]["client_secret"] == "[REDACTED]"
    assert validated["authorization"] == "[REDACTED]"
    assert validated["payload_sha256"]
    assert validated["manual_execution_ref"] == "receipt-123"


def test_manual_event_envelope_rejects_noncanonical_event_id_and_missing_ordinal():
    event = {
        "schema_version": "event-v1", "event_id": "legacy-id", "event_type": "FILL_EVENT",
        "event_timestamp": "2026-12-03T11:00:00Z", "ingest_timestamp": "2026-12-03T11:01:00Z",
        "source": "manual_entry", "manual_input_id": "m1", "scope": {"instrument_id": "GOLD"},
        "payload": {"quantity": "1.0"},
    }
    with pytest.raises(SchemaValidationError, match="manual event identity fields"):
        validate_event_envelope(event, supported_event_types={"FILL_EVENT"})
    identity_args = {
        "schema_version": "event-v1", "manual_input_id": "m1", "event_type": "FILL_EVENT",
        "event_timestamp": "2026-12-03T11:00:00Z", "event_ordinal": 0,
        "scope": {"instrument_id": "GOLD"}, "payload": {"quantity": "1.0"},
    }
    event["event_ordinal"] = 0
    event["event_id"] = manual_event_id(**identity_args)
    validated = validate_event_envelope(event, supported_event_types={"FILL_EVENT"})
    assert validated["event_ordinal"] == 0
    event["event_ordinal"] = 1
    with pytest.raises(SchemaValidationError, match="canonical D3"):
        validate_event_envelope(event, supported_event_types={"FILL_EVENT"})


def test_event_envelope_requires_explicit_versioned_event_type_allowlist():
    event = {
        "schema_version": "event-v1", "event_id": "e1", "event_type": "FILL_EVENT",
        "event_timestamp": "2026-12-03T11:00:00Z", "ingest_timestamp": "2026-12-03T11:01:00Z",
        "source": "manual_entry", "manual_input_id": "m1", "scope": {"instrument_id": "GOLD"},
        "payload": {},
    }
    with pytest.raises(SchemaValidationError, match="allowlist is required"):
        validate_event_envelope(event)
    with pytest.raises(SchemaValidationError, match="non-empty string allowlist"):
        validate_event_envelope(event, supported_event_types=set())
    with pytest.raises(SchemaValidationError, match="non-empty string allowlist"):
        validate_event_envelope(event, supported_event_types="FILL_EVENT")
    with pytest.raises(SchemaValidationError, match="non-empty string allowlist"):
        validate_event_envelope(event, supported_event_types=[["FILL_EVENT"]])


def test_unknown_event_type_is_rejected_when_allowlist_is_supplied():
    event = {
        "schema_version": "event-v1", "event_id": "e1", "event_type": "UNKNOWN",
        "event_timestamp": "2026-12-03T11:00:00Z", "ingest_timestamp": "2026-12-03T11:01:00Z",
        "source": "manual_entry", "manual_input_id": "m1", "scope": {"instrument_id": "GOLD"},
        "payload": {},
    }
    with pytest.raises(SchemaValidationError):
        validate_event_envelope(event, supported_event_types={"FILL_EVENT"})


def test_manual_event_id_is_deterministic_scoped_and_ordinal_sensitive():
    args = dict(
        schema_version="event-v1", manual_input_id="manual-001",
        event_type="FILL_EVENT", event_timestamp="2026-12-03T11:00:00Z", event_ordinal=0,
        scope={"instrument_id": "GOLD", "strategy_id": "TREND_FOLLOWING_V1E"},
        payload={"quantity": "1.25", "price": "4200.50"},
    )
    first = manual_event_id(**args)
    assert first == manual_event_id(**args)
    assert first.startswith("evt_")
    assert first != manual_event_id(**{**args, "event_ordinal": 1})
    assert first == manual_event_id(**{**args, "event_timestamp": "2026-12-03T12:00:00+01:00"})
    assert first != manual_event_id(**{**args, "event_timestamp": "2026-12-03T11:00:01Z"})
    assert first != manual_event_id(**{**args, "event_type": "COST_EVENT"})
    assert first != manual_event_id(**{**args, "payload": {"quantity": "1.25", "price": "4201.00"}})
    assert first != manual_event_id(**{**args, "scope": {"instrument_id": "SILVER"}})
    for changed in (
        {**args, "event_timestamp": "2026-12-03T11:00:00"}, 
        {**args, "event_ordinal": True},
        {**args, "event_ordinal": -1},
        {**args, "scope": {}},
        {**args, "payload": []},
    ):
        with pytest.raises(ValueError):
            manual_event_id(**changed)


def test_transaction_id_is_stable_and_sensitive_to_write_set():
    args = dict(
        manual_input_ids=["m2", "m1", "m1"],
        event_ids=["e2", "e1"],
        write_set_hash="b" * 64,
        schema_version="tx-v1",
    )
    first = stable_transaction_id(**args)
    second = stable_transaction_id(**{**args, "manual_input_ids": ["m1", "m2"]})
    assert first == second
    assert first.startswith("tx_")
    assert first != stable_transaction_id(**{**args, "write_set_hash": "c" * 64})


def test_redaction_happens_before_payload_hash_and_does_not_mutate_source():
    payload = {"amount": "10.00", "api_key": "private", "nested": {"refresh_token": "secret"}}
    redacted, digest = redacted_payload_and_hash(payload)
    assert redacted["api_key"] == "[REDACTED]"
    assert redacted["nested"]["refresh_token"] == "[REDACTED]"
    assert payload["api_key"] == "private"
    assert digest == __import__("hashlib").sha256(canonical_json_bytes(redacted)).hexdigest()
    with pytest.raises(TypeError):
        canonical_json_bytes({"price": 1.25})


def test_layout_is_read_only_and_reports_missing_tabs():
    metadata = {
        "properties": {"title": "Private Gold State"},
        "sheets": [{"properties": {"title": name, "sheetId": i}} for i, name in enumerate(REQUIRED_TABS)],
    }
    metadata["spreadsheetId"] = "sheet-id"
    report = inspect_layout("sheet-id", metadata)
    assert report.valid
    assert report.spreadsheet_title == "Private Gold State"
    broken = inspect_layout("sheet-id", {"sheets": [{"properties": {"title": "EVENTS"}}]})
    assert not broken.valid
    with pytest.raises(ValueError):
        require_valid_layout(broken)
    with pytest.raises(ValueError):
        inspect_layout("sheet-id", {"spreadsheetId": "wrong-sheet", "sheets": []})


class _Request:
    def __init__(self, value=None, error=None):
        self.value = value
        self.error = error

    def execute(self):
        if self.error:
            raise self.error
        return self.value


class _Values:
    def get(self, **kwargs):
        return _Request({"values": [["header"], ["value"]]})


class _Spreadsheets:
    def get(self, **kwargs):
        return _Request({"spreadsheetId": kwargs["spreadsheetId"], "sheets": []})

    def values(self):
        return _Values()

    def batchUpdate(self, **kwargs):
        return _Request({"replies": [{}]})


class _Service:
    def spreadsheets(self):
        return _Spreadsheets()


def test_sheets_client_uses_only_metadata_read_values_and_atomic_batch():
    client = SheetsClient(_Service(), "sheet-id")
    assert client.get_metadata()["spreadsheetId"] == "sheet-id"
    assert client.read_values("EVENTS!A:K") == [["header"], ["value"]]
    valid_append = [{"appendCells": {
        "sheetId": 1,
        "rows": [{"values": [{"userEnteredValue": {"stringValue": "x"}}]}],
        "fields": "userEnteredValue",
    }}]
    assert client.batch_update(valid_append) == {"replies": [{}]}
    with pytest.raises(ValueError):
        client.batch_update([])
    with pytest.raises(ValueError):
        client.batch_update([{"deleteSheet": {"sheetId": 1}}])
    with pytest.raises(ValueError):
        client.batch_update([{"updateCells": {
            "start": {"sheetId": 1, "rowIndex": 1, "columnIndex": 0},
            "rows": [{"values": [{"userEnteredValue": {"formulaValue": "=1"}}]}],
            "fields": "userEnteredValue",
        }}])
    with pytest.raises(ValueError):
        client.batch_update([{"updateCells": {
            "start": {"sheetId": 1, "rowIndex": 1, "columnIndex": 0},
            "rows": [{"values": [{"userEnteredValue": {"stringValue": "x"}}]}],
            "fields": "userEnteredFormat",
        }}])


def test_sheets_api_error_does_not_expose_original_message():
    class SecretException(Exception):
        pass

    class BrokenSpreadsheets:
        def get(self, **kwargs):
            return _Request(error=SecretException("private cell value and access token"))

    class BrokenService:
        def spreadsheets(self):
            return BrokenSpreadsheets()

    with pytest.raises(SheetsApiError) as caught:
        SheetsClient(BrokenService(), "sheet-id").get_metadata()
    assert "private cell value" not in str(caught.value)
    assert "access token" not in str(caught.value)


def test_manual_input_header_projection_excludes_only_metadata_fields():
    fields = manual_input_fields_from_headers([
        "strategy_id", "status", "manual_input_id", "quantity", "snapshot_hash", "submitted_at_utc",
    ])
    assert fields == ("quantity", "strategy_id")
    with pytest.raises(SchemaValidationError):
        manual_input_fields_from_headers(["strategy_id", "strategy_id"])


def test_manual_input_rejects_secret_like_columns():
    with pytest.raises(SchemaValidationError):
        validate_manual_input(
            {"manual_input_id": "m-secret", "status": "SUBMITTED", "api_key": "never-store"},
            input_fields=["api_key"],
        )


def test_sync_preflight_is_read_only_and_validates_required_tabs():
    from multi_strategy.sync import preflight_layout

    metadata = {
        "spreadsheetId": "sheet-id",
        "properties": {"title": "Private Gold State"},
        "sheets": [{"properties": {"title": name, "sheetId": i}} for i, name in enumerate(REQUIRED_TABS)],
    }

    class ReadOnlyClient:
        spreadsheet_id = "sheet-id"
        batch_calls = 0

        def get_metadata(self):
            return metadata

        def read_values(self, _range):
            raise AssertionError("preflight must not read business rows")

        def batch_update(self, _requests):
            self.batch_calls += 1
            raise AssertionError("preflight must never write")

    client = ReadOnlyClient()
    report = preflight_layout(client)
    assert report.valid
    assert client.batch_calls == 0


def test_sync_preflight_fails_closed_when_required_tab_is_missing():
    from multi_strategy.sync import preflight_layout

    class MissingTabClient:
        spreadsheet_id = "sheet-id"

        def get_metadata(self):
            return {"spreadsheetId": "sheet-id", "sheets": []}

    with pytest.raises(ValueError, match="missing required tabs"):
        preflight_layout(MissingTabClient())


def test_only_transaction_writer_calls_the_sheets_batch_update_boundary():
    package = Path(__file__).parents[1] / "multi_strategy"
    callers = []
    for path in package.glob("*.py"):
        source = path.read_text(encoding="utf-8")
        if re.search(r"\.batch_update\s*\(", source):
            callers.append(path.name)
    assert callers == ["transaction.py"]


def test_sheets_service_object_is_not_exposed_as_a_public_attribute():
    client = SheetsClient(_Service(), "sheet-id")
    assert not hasattr(client, "service")



def test_manual_event_ordering_uses_utc_ingest_time_and_sort_only_hash():
    from multi_strategy.event_ordering import manual_event_order_key, sort_manual_events

    later_ingest = {
        "event_id": "evt-b", "event_timestamp": "2026-12-03T12:00:00+01:00",
        "ingest_timestamp": "2026-12-03T11:05:00Z", "source": "manual_entry", "payload": {"quantity": "2"},
        "sequence_number": 1, "broker_order_id": "must-not-be-used",
    }
    earlier_ingest = {
        "event_id": "evt-a", "event_timestamp": "2026-12-03T11:00:00Z",
        "ingest_timestamp": "2026-12-03T11:01:00Z", "source": "manual_entry", "payload": {"quantity": "1"},
        "sequence_number": 999, "broker_order_id": "also-ignored",
    }
    assert manual_event_order_key(later_ingest)[:2] == (
        "2026-12-03T11:00:00.000000Z", "2026-12-03T11:05:00.000000Z"
    )
    ordered = sort_manual_events([later_ingest, earlier_ingest])
    assert [item["event_id"] for item in ordered] == ["evt-a", "evt-b"]
    assert later_ingest["event_id"] == "evt-b"  # sorting never rewrites identity


def test_manual_event_ordering_rejects_missing_timezone_or_payload():
    from multi_strategy.event_ordering import EventOrderingError, manual_event_order_key

    event = {
        "event_id": "evt-a", "event_timestamp": "2026-12-03T11:00:00",
        "ingest_timestamp": "2026-12-03T11:01:00Z", "source": "manual_entry", "payload": {},
    }
    with pytest.raises(EventOrderingError):
        manual_event_order_key(event)
    event["event_timestamp"] = "2026-12-03T11:00:00Z"
    event["payload"] = []
    with pytest.raises(EventOrderingError):
        manual_event_order_key(event)


def test_manual_event_ordering_rejects_non_manual_source():
    from multi_strategy.event_ordering import EventOrderingError, manual_event_order_key

    event = {
        "event_id": "evt-a", "event_timestamp": "2026-12-03T11:00:00Z",
        "ingest_timestamp": "2026-12-03T11:01:00Z", "source": "broker", "payload": {},
    }
    with pytest.raises(EventOrderingError, match="source=manual_entry"):
        manual_event_order_key(event)


def test_quarantine_redacts_payload_and_scope_before_hashing():
    from multi_strategy.quarantine import build_quarantine_record

    record = build_quarantine_record(
        quarantine_id="q-001", schema_version="quarantine-v1", source="manual_entry",
        received_at="2026-12-03T11:00:00+01:00", error_code="INVALID_FILL",
        payload={"quantity": "1.0", "api_key": "secret"},
        scope={"instrument_id": "GOLD", "access_token": "secret"}, manual_input_id="manual-001",
    )
    assert record["payload"]["api_key"] == "[REDACTED]"
    assert record["scope"]["access_token"] == "[REDACTED]"
    assert record["received_at"] == "2026-12-03T10:00:00.000000Z"
    assert len(record["payload_sha256"]) == 64


def test_quarantine_duplicate_requires_same_source_payload_and_manual_input_id():
    from multi_strategy.quarantine import build_quarantine_record, is_proven_quarantine_duplicate

    base = dict(
        schema_version="quarantine-v1", source="manual_entry",
        received_at="2026-12-03T11:00:00Z", error_code="INVALID_FILL",
        payload={"quantity": "1.0"}, manual_execution_ref="receipt-shared",
    )
    first = build_quarantine_record(quarantine_id="q-1", manual_input_id="m-1", **base)
    retry = build_quarantine_record(quarantine_id="q-2", manual_input_id="m-1", **base)
    other_input = build_quarantine_record(quarantine_id="q-3", manual_input_id="m-2", **base)
    no_identity = build_quarantine_record(quarantine_id="q-4", **base)
    assert is_proven_quarantine_duplicate(first, retry)
    assert not is_proven_quarantine_duplicate(first, other_input)
    assert not is_proven_quarantine_duplicate(no_identity, no_identity)
    tampered = {**retry, "payload": {"quantity": "2.0"}}
    assert not is_proven_quarantine_duplicate(first, tampered)


def test_quarantine_duplicate_requires_same_error_schema_and_scope():
    from multi_strategy.quarantine import build_quarantine_record, is_proven_quarantine_duplicate

    base = dict(
        schema_version="quarantine-v1", source="manual_entry",
        received_at="2026-12-03T11:00:00Z", error_code="INVALID_FILL",
        payload={"quantity": "1.0"}, scope={"instrument_id": "GOLD"},
    )
    first = build_quarantine_record(quarantine_id="q-base", manual_input_id="m-1", **base)
    changed_error = build_quarantine_record(
        quarantine_id="q-error", manual_input_id="m-1", **{**base, "error_code": "INVALID_PRICE"}
    )
    changed_schema = build_quarantine_record(
        quarantine_id="q-schema", manual_input_id="m-1", **{**base, "schema_version": "quarantine-v2"}
    )
    changed_scope = build_quarantine_record(
        quarantine_id="q-scope", manual_input_id="m-1",
        **{**base, "scope": {"instrument_id": "SILVER"}}
    )
    assert not is_proven_quarantine_duplicate(first, changed_error)
    assert not is_proven_quarantine_duplicate(first, changed_schema)
    assert not is_proven_quarantine_duplicate(first, changed_scope)


def test_quarantine_rejects_missing_timezone_and_never_invents_ids():
    from multi_strategy.quarantine import QuarantineValidationError, build_quarantine_record

    with pytest.raises(QuarantineValidationError):
        build_quarantine_record(
            quarantine_id="", schema_version="q-v1", source="manual_entry",
            received_at="2026-12-03T11:00:00", error_code="BAD", payload={},
        )
