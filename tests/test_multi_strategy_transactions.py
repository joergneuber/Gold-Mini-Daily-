from __future__ import annotations

import json

import pytest

from multi_strategy.identifiers import redacted_payload_and_hash

from multi_strategy.sheets_client import SheetsApiError
from multi_strategy.transaction import (
    AppendRows,
    ManualInputStatusUpdate,
    TransactionDataError,
    TransactionIntegrityError,
    TransactionOutcomeUnknown,
    TransactionRejected,
    TransactionPlan,
    TransactionWriter,
    TRANSACTION_HEADERS,
    UpdateCells,
)

MANUAL_INPUT_HASH = redacted_payload_and_hash({"strategy_id": "V1E", "quantity": "1.25"})[1]


class FakeClient:
    def __init__(self, *, duplicate_event=False, fail_mode=None, drop_event=False, drop_marker=False):
        self.sheet_ids = {"EVENTS": 1, "POSITIONS": 2, "TRANSACTIONS": 3, "MANUAL_INPUT": 4}
        self.tabs = {
            "EVENTS": [["event_id", "event_type", "event_timestamp"]],
            "TRANSACTIONS": [list(TRANSACTION_HEADERS)],
            "POSITIONS": [["position_id", "status"]],
            "MANUAL_INPUT": [
                ["strategy_id", "quantity", "manual_input_id", "snapshot_hash", "submitted_at_utc", "status"],
                ["V1E", "1.25", "manual-1", MANUAL_INPUT_HASH, "2026-12-03T11:00:00Z", "SUBMITTED"],
            ],
        }
        if duplicate_event:
            self.tabs["EVENTS"].append(["event-1", "FILL_EVENT", "2026-12-03T11:00:00Z"])
        self.ranges = {}
        self.fail_mode = fail_mode
        self.drop_event = drop_event
        self.drop_marker = drop_marker
        self.batch_calls = 0

    def read_values(self, range_a1):
        tab_name = range_a1.split("!", 1)[0].strip("'")
        if range_a1.endswith("!1:1"):
            return self.tabs[tab_name][:1]
        if range_a1 == "EVENTS!A:Z":
            return self.tabs["EVENTS"]
        if range_a1 == "MANUAL_INPUT!A2:F2":
            return [self.tabs["MANUAL_INPUT"][1]]
        if range_a1 == "MANUAL_INPUT!F2:F2":
            return [[self.tabs["MANUAL_INPUT"][1][5]]]
        if range_a1 == "TRANSACTIONS!A:K":
            return self.tabs["TRANSACTIONS"]
        return self.ranges.get(range_a1, [])

    @staticmethod
    def _decode_rows(rows):
        return [
            [cell.get("userEnteredValue", {}).get("stringValue", "") for cell in row["values"]]
            for row in rows
        ]

    def batch_update(self, requests):
        self.batch_calls += 1
        if self.fail_mode == "before":
            raise SheetsApiError("atomic batch update", None, "Timeout")
        if self.fail_mode == "forbidden":
            raise SheetsApiError("atomic batch update", 403, "Forbidden")
        for request in requests:
            if "appendCells" in request:
                body = request["appendCells"]
                tab_name = next(name for name, sheet_id in self.sheet_ids.items() if sheet_id == body["sheetId"])
                rows = self._decode_rows(body["rows"])
                if tab_name == "EVENTS" and self.drop_event:
                    continue
                if tab_name == "TRANSACTIONS" and self.drop_marker:
                    continue
                self.tabs.setdefault(tab_name, []).extend(rows)
            elif "updateCells" in request:
                body = request["updateCells"]
                tab_name = next(name for name, sheet_id in self.sheet_ids.items() if sheet_id == body["start"]["sheetId"])
                rows = self._decode_rows(body["rows"])
                if tab_name == "MANUAL_INPUT":
                    self.tabs["MANUAL_INPUT"][body["start"]["rowIndex"]][body["start"]["columnIndex"]] = rows[0][0]
                else:
                    self.ranges[f"{tab_name}!A2:B2"] = rows
        if self.fail_mode == "after":
            raise SheetsApiError("atomic batch update", None, "Timeout")
        return {"replies": [{} for _ in requests]}


def make_plan():
    return TransactionPlan(
        manual_input_ids=("manual-1",),
        input_snapshot_hashes={"manual-1": MANUAL_INPUT_HASH},
        event_ids=("event-1",),
        schema_version="transaction-v1",
        replay_version="replay-v1",
        created_at_utc="2026-12-03T11:00:00Z",
        appends=(
            AppendRows(
                tab_name="EVENTS",
                rows=(("event-1", "FILL_EVENT", "2026-12-03T11:00:00Z"),),
                key_column_index=0,
                readback_range="EVENTS!A:Z",
            ),
        ),
        updates=(
            UpdateCells(
                tab_name="POSITIONS",
                start_row_index=1,
                start_column_index=0,
                rows=(("position-1", "OPEN"),),
                readback_range="POSITIONS!A2:B2",
            ),
        ),
        manual_input_status_updates=(
            ManualInputStatusUpdate(
                manual_input_id="manual-1", snapshot_hash=MANUAL_INPUT_HASH, row_index=1,
                input_snapshot_range="MANUAL_INPUT!A2:F2", status_range="MANUAL_INPUT!F2:F2",
                new_status="PROCESSED",
            ),
        ),
    )


def make_writer(client):
    return TransactionWriter(
        client,
        {"EVENTS": 1, "POSITIONS": 2, "TRANSACTIONS": 3, "MANUAL_INPUT": 4},
        {
            "EVENTS": ("event_id", "event_type", "event_timestamp"),
            "POSITIONS": ("position_id", "status"),
            "MANUAL_INPUT": ("strategy_id", "quantity", "manual_input_id", "snapshot_hash", "submitted_at_utc", "status"),
        },
    )


def test_commit_publishes_event_projection_and_marker_in_one_batch():
    client = FakeClient()
    result = make_writer(client).commit(make_plan())
    assert result.status == "COMMITTED"
    assert not result.already_committed
    assert client.batch_calls == 1
    assert client.tabs["EVENTS"][1][0] == "event-1"
    assert client.tabs["TRANSACTIONS"][1][1] == result.transaction_id
    assert client.tabs["TRANSACTIONS"][1][2] == "PREPARED"
    assert "MANUAL_INPUT" in json.loads(client.tabs["TRANSACTIONS"][1][6])
    assert client.ranges["POSITIONS!A2:B2"] == [["position-1", "OPEN"]]
    assert client.tabs["MANUAL_INPUT"][1][5] == "PROCESSED"


def test_transaction_marker_id_is_recomputed_from_persisted_metadata():
    client = FakeClient()
    writer = make_writer(client)
    writer.commit(make_plan())
    marker = client.tabs["TRANSACTIONS"][1]
    marker[1] = "tx_" + "f" * 64
    with pytest.raises(TransactionIntegrityError, match="does not match its identity metadata"):
        writer._read_transactions()


def test_repeated_same_transaction_is_idempotent_and_does_not_write_again():
    client = FakeClient()
    writer = make_writer(client)
    first = writer.commit(make_plan())
    second = writer.commit(make_plan())
    assert second.transaction_id == first.transaction_id
    assert second.already_committed
    assert client.batch_calls == 1


def test_lost_response_after_atomic_apply_is_resolved_by_read_after_write():
    client = FakeClient(fail_mode="after")
    result = make_writer(client).commit(make_plan())
    assert result.status == "COMMITTED"
    assert client.batch_calls == 1


def test_lost_response_without_marker_is_unknown_and_never_blindly_retried():
    client = FakeClient(fail_mode="before")
    with pytest.raises(TransactionOutcomeUnknown):
        make_writer(client).commit(make_plan())
    assert client.batch_calls == 1


def test_duplicate_event_key_blocks_write_before_batch():
    client = FakeClient(duplicate_event=True)
    with pytest.raises(TransactionDataError):
        make_writer(client).commit(make_plan())
    assert client.batch_calls == 0


def test_same_manual_input_id_cannot_be_rebooked_under_a_different_write_set():
    client = FakeClient()
    writer = make_writer(client)
    writer.commit(make_plan())
    changed = TransactionPlan(
        **{
            **make_plan().__dict__,
            "event_ids": ("event-2",),
            "appends": (
                AppendRows("EVENTS", (("event-2", "FILL_EVENT", "2026-12-03T11:01:00Z"),), 0, "EVENTS!A:Z"),
            ),
        }
    )
    with pytest.raises(TransactionDataError):
        writer.commit(changed)
    assert client.batch_calls == 1


def test_missing_part_of_successful_write_set_is_integrity_error():
    client = FakeClient(drop_event=True)
    with pytest.raises(TransactionIntegrityError):
        make_writer(client).commit(make_plan())
    assert client.batch_calls == 1


def test_wrong_header_schema_blocks_write_before_batch():
    client = FakeClient()
    client.tabs["EVENTS"][0] = ["wrong", "event_type", "event_timestamp"]
    with pytest.raises(TransactionDataError):
        make_writer(client).commit(make_plan())
    assert client.batch_calls == 0


def test_definitive_api_rejection_is_not_retried():
    client = FakeClient(fail_mode="forbidden")
    with pytest.raises(TransactionRejected):
        make_writer(client).commit(make_plan())
    assert client.batch_calls == 1


def test_lost_response_with_partial_readback_is_integrity_error_not_retry():
    client = FakeClient(fail_mode="after", drop_event=True)
    with pytest.raises(TransactionIntegrityError):
        make_writer(client).commit(make_plan())
    assert client.batch_calls == 1


def test_corrupt_existing_transaction_log_blocks_new_write():
    client = FakeClient()
    writer = make_writer(client)
    writer.commit(make_plan())
    client.tabs["TRANSACTIONS"][1][3] = "not-json"
    next_plan = TransactionPlan(
        manual_input_ids=(),
        input_snapshot_hashes={},
        event_ids=("event-2",),
        schema_version="transaction-v1",
        replay_version="replay-v1",
        created_at_utc="2026-12-03T11:01:00Z",
        appends=(
            AppendRows(
                tab_name="EVENTS",
                rows=(("event-2", "FILL_EVENT", "2026-12-03T11:01:00Z"),),
                key_column_index=0,
                readback_range="EVENTS!A:Z",
            ),
        ),
    )
    with pytest.raises(TransactionDataError):
        writer.commit(next_plan)
    assert client.batch_calls == 1


def test_update_range_must_match_updatecells_start_and_dimensions():
    client = FakeClient()
    plan = make_plan()
    bad_update = UpdateCells(
        tab_name="POSITIONS",
        start_row_index=1,
        start_column_index=0,
        rows=(("position-1", "OPEN"),),
        readback_range="POSITIONS!A3:B3",
    )
    invalid = TransactionPlan(
        **{**plan.__dict__, "updates": (bad_update,)},
    )
    with pytest.raises(TransactionDataError):
        make_writer(client).commit(invalid)
    assert client.batch_calls == 0


@pytest.mark.parametrize("readback", ["EVENTS!A1:C100", "EVENTS!B:Z", "EVENTS!A:B"])
def test_append_readback_must_cover_all_rows_and_schema_columns(readback):
    client = FakeClient()
    plan = make_plan()
    append = AppendRows("EVENTS", (("event-1", "FILL_EVENT", "2026-12-03T11:00:00Z"),), 0, readback)
    invalid = TransactionPlan(**{**plan.__dict__, "appends": (append,)})
    with pytest.raises(TransactionDataError, match="append readback_range"):
        make_writer(client)._validate_plan(invalid)
    assert client.batch_calls == 0


def test_append_readback_may_cover_more_columns_than_schema():
    client = FakeClient()
    plan = make_plan()
    append = AppendRows("EVENTS", (("event-1", "FILL_EVENT", "2026-12-03T11:00:00Z"),), 0, "EVENTS!A:Z")
    valid = TransactionPlan(**{**plan.__dict__, "appends": (append,)})
    make_writer(client)._validate_plan(valid)


def test_update_cells_may_end_at_schema_boundary():
    client = FakeClient()
    plan = make_plan()
    valid_update = UpdateCells(
        tab_name="POSITIONS", start_row_index=1, start_column_index=1,
        rows=(("OPEN",),), readback_range="POSITIONS!B2:B2",
    )
    valid = TransactionPlan(**{**plan.__dict__, "updates": (valid_update,)})
    make_writer(client)._validate_plan(valid)


@pytest.mark.parametrize(
    "start_column, row, readback",
    [(1, ("OPEN", "EXTRA"), "POSITIONS!B2:C2"), (2, ("OUTSIDE",), "POSITIONS!C2:C2")],
)
def test_update_cells_cannot_write_beyond_schema_width(start_column, row, readback):
    client = FakeClient()
    plan = make_plan()
    invalid_update = UpdateCells(
        tab_name="POSITIONS", start_row_index=1, start_column_index=start_column,
        rows=(row,), readback_range=readback,
    )
    invalid = TransactionPlan(**{**plan.__dict__, "updates": (invalid_update,)})
    with pytest.raises(TransactionDataError, match="exceeds configured schema width"):
        make_writer(client)._validate_plan(invalid)
    assert client.batch_calls == 0


def test_append_data_without_atomic_marker_is_integrity_error():
    client = FakeClient(fail_mode="after", drop_marker=True)
    with pytest.raises(TransactionIntegrityError):
        make_writer(client).commit(make_plan())
    assert client.batch_calls == 1


def test_projection_only_transaction_is_rejected_without_append_record():
    client = FakeClient()
    plan = make_plan()
    projection_only = TransactionPlan(
        **{**plan.__dict__, "appends": ()},
    )
    with pytest.raises(TransactionDataError):
        make_writer(client).commit(projection_only)
    assert client.batch_calls == 0


def test_events_append_key_must_be_the_declared_event_id_column():
    client = FakeClient()
    plan = make_plan()
    wrong_key = AppendRows(
        "EVENTS",
        (("FILL_EVENT", "event-1", "2026-12-03T11:00:00Z"),),
        1,
        "EVENTS!A:Z",
    )
    invalid = TransactionPlan(**{**plan.__dict__, "appends": (wrong_key,)})
    with pytest.raises(TransactionDataError, match="event_id column"):
        make_writer(client)._validate_plan(invalid)
    assert client.batch_calls == 0


def test_event_append_ids_must_be_in_transaction_event_ids():
    client = FakeClient()
    plan = TransactionPlan(
        **{**make_plan().__dict__, "event_ids": ("different-event",)},
    )
    with pytest.raises(TransactionDataError):
        make_writer(client).commit(plan)
    assert client.batch_calls == 0


def test_transaction_event_ids_must_exactly_match_appended_events():
    client = FakeClient()
    plan = TransactionPlan(**{**make_plan().__dict__, "event_ids": ("event-1", "event-2")})
    with pytest.raises(TransactionDataError, match="exactly match"):
        make_writer(client).commit(plan)
    assert client.batch_calls == 0


def test_manual_input_snapshot_mismatch_blocks_before_batch():
    client = FakeClient()
    client.tabs["MANUAL_INPUT"][1][1] = "1.50"
    with pytest.raises(TransactionDataError):
        make_writer(client).commit(make_plan())
    assert client.batch_calls == 0


def test_manual_input_must_be_submitted_before_transaction():
    client = FakeClient()
    client.tabs["MANUAL_INPUT"][1][5] = "DRAFT"
    with pytest.raises(TransactionDataError):
        make_writer(client).commit(make_plan())
    assert client.batch_calls == 0


def test_manual_input_status_update_without_marker_is_integrity_error():
    client = FakeClient(fail_mode="after", drop_event=True, drop_marker=True)
    with pytest.raises(TransactionIntegrityError):
        make_writer(client).commit(make_plan())
    assert client.batch_calls == 1
