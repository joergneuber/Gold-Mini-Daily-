"""Atomic Sheets transaction writer with fail-safe Lost Response handling.

One batchUpdate publishes the complete write set and its PREPARED marker.
Unknown outcomes are read back; this module never blindly retries.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from .identifiers import canonical_json_bytes, require_event_id, require_stable_manual_input_id
from .schemas import SchemaValidationError, manual_input_fields_from_headers, parse_explicit_timestamp, validate_manual_input
from .sheets_client import SheetsApiError

TRANSACTION_TAB = "TRANSACTIONS"
TRANSACTION_HEADERS = (
    "schema_version", "transaction_id", "status", "manual_input_ids_json",
    "input_snapshot_hashes_json", "event_ids_json", "affected_tabs_json",
    "replay_version", "write_set_sha256", "created_at_utc", "publish_marker",
)
PUBLISH_MARKER = "GOOGLE_SHEETS_BATCH_V1"
APPEND_ONLY_TABS = {"EVENTS", "QUARANTINE", "OUTBOX", "OUTBOX_RECEIPTS", "AUDIT"}
PROJECTION_TABS = {"POSITIONS", "PORTFOLIO", "CONTROL"}
DEFINITIVE_REJECTION_CODES = {400, 401, 403, 404, 405, 412}


class TransactionDataError(RuntimeError):
    """Existing Sheet state or requested write set is inconsistent."""


class TransactionRejected(RuntimeError):
    """Sheets definitively rejected the batch; no automatic retry is attempted."""


class TransactionOutcomeUnknown(RuntimeError):
    """The batch outcome cannot be proven; manual recovery is required."""


class TransactionIntegrityError(RuntimeError):
    """A marker or read-back exists but does not match the complete write set."""


@dataclass(frozen=True)
class AppendRows:
    tab_name: str
    rows: tuple[tuple[str, ...], ...]
    key_column_index: int
    readback_range: str


@dataclass(frozen=True)
class UpdateCells:
    tab_name: str
    start_row_index: int
    start_column_index: int
    rows: tuple[tuple[str, ...], ...]
    readback_range: str


@dataclass(frozen=True)
class ManualInputStatusUpdate:
    manual_input_id: str
    snapshot_hash: str
    row_index: int
    input_snapshot_range: str
    status_range: str
    new_status: str


@dataclass(frozen=True)
class TransactionPlan:
    manual_input_ids: tuple[str, ...]
    input_snapshot_hashes: Mapping[str, str]
    event_ids: tuple[str, ...]
    schema_version: str
    replay_version: str
    created_at_utc: str
    appends: tuple[AppendRows, ...] = ()
    updates: tuple[UpdateCells, ...] = ()
    manual_input_status_updates: tuple[ManualInputStatusUpdate, ...] = ()


@dataclass(frozen=True)
class TransactionResult:
    transaction_id: str
    write_set_sha256: str
    status: str = "COMMITTED"
    already_committed: bool = False


def _sha256(value: Any) -> bool:
    if not isinstance(value, str) or len(value) != 64:
        return False
    try:
        int(value, 16)
        return True
    except ValueError:
        return False


def _tab_from_range(value: str) -> str:
    if not isinstance(value, str) or "!" not in value:
        raise TransactionDataError("readback_range must be a qualified A1 range")
    return value.split("!", 1)[0].strip().strip("'")


def _check_append_readback_range(value: str, tab_name: str, schema_width: int) -> None:
    """Require a full-column readback starting at A and covering the whole schema."""
    match = re.fullmatch(
        r"(?:'([^']+)'|([A-Za-z0-9_]+))!\$?([A-Z]+):\$?([A-Z]+)",
        value,
    )
    if not match:
        raise TransactionDataError("append readback_range must cover complete columns")
    tab = match.group(1) or match.group(2)
    first_column, last_column = _column_index(match.group(3)), _column_index(match.group(4))
    if tab != tab_name or first_column != 0 or last_column < schema_width - 1:
        raise TransactionDataError("append readback_range must start at column A and cover the complete schema")


def _column_index(letters: str) -> int:
    result = 0
    for char in letters.upper():
        result = result * 26 + ord(char) - 64
    return result - 1


def _check_update_range(op: UpdateCells) -> None:
    match = re.fullmatch(
        r"(?:'([^']+)'|([A-Za-z0-9_]+))!\$?([A-Z]+)\$?(\d+):\$?([A-Z]+)\$?(\d+)",
        op.readback_range,
    )
    if not match:
        raise TransactionDataError("update readback_range must be a rectangular A1 range")
    tab = match.group(1) or match.group(2)
    c1, r1, c2, r2 = match.group(3), int(match.group(4)), match.group(5), int(match.group(6))
    if tab != op.tab_name or r1 - 1 != op.start_row_index or _column_index(c1) != op.start_column_index:
        raise TransactionDataError("update readback_range start does not match updateCells start")
    if r2 - r1 + 1 != len(op.rows) or _column_index(c2) - _column_index(c1) + 1 != len(op.rows[0]):
        raise TransactionDataError("update readback_range dimensions do not match update rows")


def _validate_rows(rows: Sequence[Sequence[str]], label: str) -> tuple[tuple[str, ...], ...]:
    if not rows or any(not isinstance(row, (tuple, list)) or not row for row in rows):
        raise TransactionDataError(f"{label} must contain non-empty rows")
    normalized = tuple(tuple(row) for row in rows)
    if any(not isinstance(value, str) for row in normalized for value in row):
        raise TransactionDataError(f"{label} must use text values; exact decimals are strings")
    if len({len(row) for row in normalized}) != 1:
        raise TransactionDataError(f"{label} must be rectangular")
    return normalized


def _cells(rows: Sequence[Sequence[str]]) -> list[dict[str, Any]]:
    return [{"values": [{"userEnteredValue": {"stringValue": value}} for value in row]} for row in rows]


def _pad(row: Sequence[Any], width: int) -> tuple[str, ...]:
    values = list(row[:width])
    values.extend([""] * max(0, width - len(values)))
    return tuple("" if value is None else str(value) for value in values)


def _json(value: Any) -> str:
    return canonical_json_bytes(value).decode("utf-8")


class TransactionWriter:
    """Single-writer publisher; caller must enforce repo-wide Actions concurrency."""

    def __init__(self, client: Any, sheet_ids: Mapping[str, int], expected_headers: Mapping[str, Sequence[str]]):
        if not isinstance(sheet_ids, Mapping) or not isinstance(expected_headers, Mapping):
            raise TransactionDataError("sheet_ids and expected_headers must be mappings")
        if any(not isinstance(name, str) or not isinstance(value, int) or isinstance(value, bool) or value < 0
               for name, value in sheet_ids.items()):
            raise TransactionDataError("sheetIds must map tab names to non-negative integer IDs")
        headers: dict[str, tuple[str, ...]] = {}
        for name, values in expected_headers.items():
            if (not isinstance(name, str) or not isinstance(values, (tuple, list)) or not values
                    or any(not isinstance(value, str) or not value for value in values)
                    or len(set(values)) != len(values)):
                raise TransactionDataError("expected_headers must contain unique, non-empty text header lists")
            headers[name] = tuple(values)
        self.client = client
        self.sheet_ids = dict(sheet_ids)
        self.headers = headers

    def _validate_plan(self, plan: TransactionPlan) -> None:
        if not isinstance(plan, TransactionPlan):
            raise TransactionDataError("plan must be a TransactionPlan")
        if not (plan.manual_input_ids or plan.event_ids):
            raise TransactionDataError("transaction must reference at least one manual input or event")
        if not isinstance(plan.appends, (tuple, list)) or not isinstance(plan.updates, (tuple, list)) or not isinstance(plan.manual_input_status_updates, (tuple, list)):
            raise TransactionDataError("transaction operations must be sequences")
        if not plan.appends:
            raise TransactionDataError("every state transaction must append an immutable event, audit, outbox, or quarantine record")
        if (any(not isinstance(value, str) or not value for value in plan.manual_input_ids)
                or any(not isinstance(value, str) or not value for value in plan.event_ids)):
            raise TransactionDataError("manual_input_ids and event_ids must be non-empty strings")
        if len(set(plan.manual_input_ids)) != len(plan.manual_input_ids) or len(set(plan.event_ids)) != len(plan.event_ids):
            raise TransactionDataError("manual_input_ids and event_ids must be unique")
        for item in plan.manual_input_ids:
            require_stable_manual_input_id(item)
        for item in plan.event_ids:
            require_event_id(item)
        if not isinstance(plan.input_snapshot_hashes, Mapping) or set(plan.input_snapshot_hashes) != set(plan.manual_input_ids):
            raise TransactionDataError("each manual_input_id must have exactly one snapshot hash")
        if not all(_sha256(value) for value in plan.input_snapshot_hashes.values()):
            raise TransactionDataError("input snapshot hashes must be SHA-256 digests")
        if (not isinstance(plan.schema_version, str) or not plan.schema_version.strip()
                or not isinstance(plan.replay_version, str) or not plan.replay_version.strip()):
            raise TransactionDataError("schema_version and replay_version are required")
        try:
            parse_explicit_timestamp(plan.created_at_utc, "created_at_utc")
        except SchemaValidationError:
            raise TransactionDataError("created_at_utc must be an explicit timezone-aware timestamp") from None

        touched: set[str] = set()
        appended_event_ids: set[str] = set()
        for op in plan.appends:
            if not isinstance(op, AppendRows) or not isinstance(op.tab_name, str) or not isinstance(op.readback_range, str):
                raise TransactionDataError("append operation has an invalid shape")
            if op.tab_name not in APPEND_ONLY_TABS or op.tab_name in touched:
                raise TransactionDataError(f"append not permitted or duplicate operation for {op.tab_name}")
            touched.add(op.tab_name)
            rows = _validate_rows(op.rows, f"append rows for {op.tab_name}")
            header = self.headers.get(op.tab_name)
            if not header or any(len(row) != len(header) for row in rows):
                raise TransactionDataError(f"append rows do not match versioned header for {op.tab_name}")
            if (isinstance(op.key_column_index, bool) or not isinstance(op.key_column_index, int)
                    or not 0 <= op.key_column_index < len(header)):
                raise TransactionDataError("append key_column_index is outside the tab schema")
            if op.tab_name == "EVENTS":
                if header[op.key_column_index] != "event_id":
                    raise TransactionDataError("EVENTS append key_column_index must identify the event_id column")
                appended_event_ids.update(row[op.key_column_index] for row in rows)
            keys = [row[op.key_column_index] for row in rows]
            if any(not key for key in keys) or len(set(keys)) != len(keys):
                raise TransactionDataError("append keys must be non-empty and unique")
            if op.tab_name not in self.sheet_ids:
                raise TransactionDataError(f"append tab or readback range is invalid for {op.tab_name}")
            _check_append_readback_range(op.readback_range, op.tab_name, len(header))

        if appended_event_ids != set(plan.event_ids):
            raise TransactionDataError("transaction event_ids must exactly match the appended EVENTS rows")

        for op in plan.updates:
            if not isinstance(op, UpdateCells) or not isinstance(op.tab_name, str) or not isinstance(op.readback_range, str):
                raise TransactionDataError("projection update has an invalid shape")
            if op.tab_name not in PROJECTION_TABS or op.tab_name in touched:
                raise TransactionDataError(f"update not permitted or duplicate operation for {op.tab_name}")
            touched.add(op.tab_name)
            _validate_rows(op.rows, f"update rows for {op.tab_name}")
            if (isinstance(op.start_row_index, bool) or not isinstance(op.start_row_index, int)
                    or isinstance(op.start_column_index, bool) or not isinstance(op.start_column_index, int)
                    or op.start_row_index < 1 or op.start_column_index < 0):
                raise TransactionDataError("updates may not overwrite header row or use negative columns")
            if not self.headers.get(op.tab_name) or op.tab_name not in self.sheet_ids:
                raise TransactionDataError(f"missing header schema or sheetId for {op.tab_name}")
            schema_width = len(self.headers[op.tab_name])
            update_width = len(op.rows[0])
            if op.start_column_index + update_width > schema_width:
                raise TransactionDataError(
                    f"update for {op.tab_name} exceeds configured schema width "
                    f"({op.start_column_index}+{update_width}>{schema_width})"
                )
            _check_update_range(op)

        if plan.manual_input_ids:
            if not plan.manual_input_status_updates or any(not isinstance(item, ManualInputStatusUpdate) for item in plan.manual_input_status_updates):
                raise TransactionDataError("each manual_input_id must have one valid status update in the transaction")
            if {item.manual_input_id for item in plan.manual_input_status_updates} != set(plan.manual_input_ids):
                raise TransactionDataError("each manual_input_id must have exactly one status update in the transaction")
            if "MANUAL_INPUT" in touched:
                raise TransactionDataError("MANUAL_INPUT may only be changed through ManualInputStatusUpdate")
            header = self.headers.get("MANUAL_INPUT")
            if not header or "manual_input_id" not in header or "snapshot_hash" not in header or "submitted_at_utc" not in header or "status" not in header:
                raise TransactionDataError("MANUAL_INPUT header is missing required metadata columns")
            if "MANUAL_INPUT" not in self.sheet_ids:
                raise TransactionDataError("missing sheetId for MANUAL_INPUT")
            status_column = header.index("status")
            seen_rows: set[int] = set()
            seen_ids: set[str] = set()
            for item in plan.manual_input_status_updates:
                if (not isinstance(item, ManualInputStatusUpdate) or not isinstance(item.manual_input_id, str)
                        or not isinstance(item.snapshot_hash, str) or not isinstance(item.input_snapshot_range, str)
                        or not isinstance(item.status_range, str) or not isinstance(item.new_status, str)
                        or isinstance(item.row_index, bool) or not isinstance(item.row_index, int)):
                    raise TransactionDataError("manual input status update has an invalid shape")
                if item.manual_input_id in seen_ids or item.row_index in seen_rows:
                    raise TransactionDataError("manual input status updates must have unique IDs and rows")
                seen_ids.add(item.manual_input_id)
                seen_rows.add(item.row_index)
                if item.manual_input_id not in plan.manual_input_ids or item.snapshot_hash != plan.input_snapshot_hashes[item.manual_input_id]:
                    raise TransactionDataError("manual input status update identity/hash does not match transaction")
                if not _sha256(item.snapshot_hash) or item.row_index < 1 or item.new_status not in {"PROCESSED", "QUARANTINED"}:
                    raise TransactionDataError("manual input status update fields are invalid")
                expected_row = item.row_index + 1
                input_match = re.fullmatch(r"MANUAL_INPUT!A(\d+):([A-Z]+)(\d+)", item.input_snapshot_range)
                if (not input_match or int(input_match.group(1)) != expected_row
                        or int(input_match.group(3)) != expected_row
                        or _column_index(input_match.group(2)) != len(header) - 1):
                    raise TransactionDataError("manual input snapshot range must cover the complete selected row")
                status_update = UpdateCells(
                    "MANUAL_INPUT", item.row_index, status_column,
                    ((item.new_status,),), item.status_range,
                )
                _check_update_range(status_update)
        elif plan.manual_input_status_updates:
            raise TransactionDataError("manual input status updates require manual_input_ids")

        if TRANSACTION_TAB not in self.sheet_ids:
            raise TransactionDataError("missing sheetId for TRANSACTIONS")
        if self.headers.get(TRANSACTION_TAB, TRANSACTION_HEADERS) != TRANSACTION_HEADERS:
            raise TransactionDataError("configured TRANSACTIONS header differs from supported schema")

    def _write_set(self, plan: TransactionPlan) -> dict[str, Any]:
        return {
            "manual_input_ids": sorted(plan.manual_input_ids),
            "input_snapshot_hashes": dict(sorted(plan.input_snapshot_hashes.items())),
            "event_ids": sorted(plan.event_ids),
            "schema_version": plan.schema_version,
            "replay_version": plan.replay_version,
            "created_at_utc": parse_explicit_timestamp(plan.created_at_utc, "created_at_utc"),
            "appends": [
                {"tab": op.tab_name, "rows": op.rows, "key_column": op.key_column_index, "readback": op.readback_range}
                for op in sorted(plan.appends, key=lambda item: item.tab_name)
            ],
            "updates": [
                {"tab": op.tab_name, "row": op.start_row_index, "column": op.start_column_index,
                 "rows": op.rows, "readback": op.readback_range}
                for op in sorted(plan.updates, key=lambda item: item.tab_name)
            ],
            "manual_input_status_updates": [
                {"manual_input_id": op.manual_input_id, "snapshot_hash": op.snapshot_hash,
                 "row_index": op.row_index, "input_snapshot_range": op.input_snapshot_range,
                 "status_range": op.status_range, "new_status": op.new_status}
                for op in sorted(plan.manual_input_status_updates, key=lambda item: item.row_index)
            ],
            "headers": {name: self.headers[name] for name in sorted(
                {op.tab_name for op in (*plan.appends, *plan.updates)}
                | ({"MANUAL_INPUT"} if plan.manual_input_status_updates else set())
            )},
        }

    def _identity(self, plan: TransactionPlan) -> tuple[str, str, tuple[str, ...], tuple[str, ...]]:
        write_hash = hashlib.sha256(canonical_json_bytes(self._write_set(plan))).hexdigest()
        affected_tabs = {op.tab_name for op in (*plan.appends, *plan.updates)}
        if plan.manual_input_status_updates:
            affected_tabs.add("MANUAL_INPUT")
        affected = tuple(sorted(affected_tabs | {TRANSACTION_TAB}))
        transaction_id = "tx_" + hashlib.sha256(canonical_json_bytes({
            "identity_version": "transaction-id-v1",
            "manual_input_ids": sorted(plan.manual_input_ids),
            "event_ids": sorted(plan.event_ids),
            "write_set_sha256": write_hash,
            "schema_version": plan.schema_version,
        })).hexdigest()
        return transaction_id, write_hash, affected, tuple(sorted(plan.event_ids))

    def _marker(self, plan: TransactionPlan, tx_id: str, write_hash: str, affected: Sequence[str]) -> tuple[str, ...]:
        return (
            plan.schema_version, tx_id, "PREPARED", _json(sorted(plan.manual_input_ids)),
            _json(dict(sorted(plan.input_snapshot_hashes.items()))), _json(sorted(plan.event_ids)),
            _json(list(affected)), plan.replay_version, write_hash,
            parse_explicit_timestamp(plan.created_at_utc, "created_at_utc"), PUBLISH_MARKER,
        )

    def _read_transactions(self) -> list[list[Any]]:
        rows = self.client.read_values("TRANSACTIONS!A:K")
        if not rows or tuple(rows[0]) != TRANSACTION_HEADERS:
            raise TransactionDataError("TRANSACTIONS header does not match supported schema")
        tx_ids: set[str] = set()
        manual_ids_seen: set[str] = set()
        for row in rows[1:]:
            if len(row) != len(TRANSACTION_HEADERS) or not all(isinstance(v, str) for v in row):
                raise TransactionDataError("TRANSACTIONS contains an incomplete marker row")
            if row[2] != "PREPARED" or row[10] != PUBLISH_MARKER or not row[0] or not row[7]:
                raise TransactionDataError("TRANSACTIONS contains an unsupported marker state")
            if not row[1].startswith("tx_") or not _sha256(row[1][3:]) or row[1] in tx_ids or not _sha256(row[8]):
                raise TransactionDataError("TRANSACTIONS contains duplicate or invalid transaction identity")
            tx_ids.add(row[1])
            try:
                manual_ids, hashes = json.loads(row[3]), json.loads(row[4])
                event_ids, affected = json.loads(row[5]), json.loads(row[6])
            except (TypeError, json.JSONDecodeError):
                raise TransactionDataError("TRANSACTIONS contains invalid JSON metadata") from None
            if (not isinstance(manual_ids, list) or not all(isinstance(x, str) and x for x in manual_ids)
                    or len(set(manual_ids)) != len(manual_ids) or _json(manual_ids) != row[3]):
                raise TransactionDataError("TRANSACTIONS contains invalid manual_input_ids")
            if (not isinstance(hashes, dict) or set(hashes) != set(manual_ids)
                    or not all(_sha256(x) for x in hashes.values())
                    or _json(dict(sorted(hashes.items()))) != row[4]):
                raise TransactionDataError("TRANSACTIONS contains invalid input snapshot hashes")
            if (not isinstance(event_ids, list) or not all(isinstance(x, str) and x for x in event_ids)
                    or len(set(event_ids)) != len(event_ids) or _json(event_ids) != row[5]):
                raise TransactionDataError("TRANSACTIONS contains invalid event_ids")
            if (not isinstance(affected, list) or not all(isinstance(x, str) and x for x in affected)
                    or affected != sorted(set(affected)) or TRANSACTION_TAB not in affected or _json(affected) != row[6]):
                raise TransactionDataError("TRANSACTIONS contains invalid affected_tabs")
            expected_tx_id = "tx_" + hashlib.sha256(canonical_json_bytes({
                "identity_version": "transaction-id-v1",
                "manual_input_ids": manual_ids,
                "event_ids": event_ids,
                "write_set_sha256": row[8],
                "schema_version": row[0],
            })).hexdigest()
            if row[1] != expected_tx_id:
                raise TransactionIntegrityError("TRANSACTIONS transaction_id does not match its identity metadata")
            if set(manual_ids).intersection(manual_ids_seen):
                raise TransactionDataError("TRANSACTIONS reuses a manual_input_id across transactions")
            manual_ids_seen.update(manual_ids)
            try:
                normalized_time = parse_explicit_timestamp(row[9], "created_at_utc")
            except ValueError:
                raise TransactionDataError("TRANSACTIONS contains an invalid created_at_utc") from None
            if normalized_time != row[9]:
                raise TransactionDataError("TRANSACTIONS created_at_utc is not normalized to UTC")
        return rows

    @staticmethod
    def _find_marker(rows: Sequence[Sequence[Any]], tx_id: str) -> list[Any] | None:
        matches = [list(row) for row in rows[1:] if len(row) > 1 and row[1] == tx_id]
        if len(matches) > 1:
            raise TransactionIntegrityError("multiple markers have the same transaction_id")
        return matches[0] if matches else None

    def _check_headers(self, plan: TransactionPlan) -> None:
        touched = {op.tab_name for op in (*plan.appends, *plan.updates)}
        if plan.manual_input_status_updates:
            touched.add("MANUAL_INPUT")
        for tab in sorted(touched):
            rows = self.client.read_values(f"{tab}!1:1")
            if not rows or tuple(rows[0]) != self.headers[tab]:
                raise TransactionDataError(f"header schema mismatch in tab {tab}")

    def _check_manual_inputs(self, tx_rows: Sequence[Sequence[Any]], plan: TransactionPlan) -> None:
        wanted = set(plan.manual_input_ids)
        for row in tx_rows[1:]:
            if wanted.intersection(json.loads(row[3])):
                raise TransactionDataError("manual_input_id was already used by another transaction")

    def _check_append_keys(self, plan: TransactionPlan) -> None:
        for op in plan.appends:
            rows = self.client.read_values(op.readback_range)
            header = self.headers[op.tab_name]
            if not rows or tuple(rows[0]) != header:
                raise TransactionDataError(f"header schema mismatch in tab {op.tab_name}")
            keys = []
            for row in rows[1:]:
                if len(row) > len(header) or any(value is not None and not isinstance(value, str) for value in row):
                    raise TransactionDataError(f"tab {op.tab_name} contains a row outside its text schema")
                key = _pad(row, len(header))[op.key_column_index]
                if not key:
                    raise TransactionDataError(f"tab {op.tab_name} contains a row without its identity key")
                keys.append(key)
            if len(keys) != len(set(keys)) or set(keys).intersection(row[op.key_column_index] for row in op.rows):
                raise TransactionDataError(f"append key already exists or is duplicated in tab {op.tab_name}")

    def _read_manual_input_row(self, item: ManualInputStatusUpdate) -> dict[str, str]:
        rows = self.client.read_values(item.input_snapshot_range)
        header = self.headers["MANUAL_INPUT"]
        if len(rows) != 1 or len(rows[0]) > len(header):
            raise TransactionDataError("MANUAL_INPUT snapshot row is missing or wider than its schema")
        if any(not isinstance(value, str) for value in rows[0]):
            raise TransactionDataError("MANUAL_INPUT values must be stored as text")
        values = _pad(rows[0], len(header))
        return dict(zip(header, values))

    def _manual_input_payload_hash(self, row: Mapping[str, str]) -> str:
        fields = manual_input_fields_from_headers(self.headers["MANUAL_INPUT"])
        payload = {field: row[field] for field in fields}
        from .identifiers import redacted_payload_and_hash
        clean, digest = redacted_payload_and_hash(payload)
        if clean != payload:
            raise TransactionDataError("MANUAL_INPUT contains secret-like fields")
        return digest

    def _check_manual_input_snapshots(self, plan: TransactionPlan) -> None:
        for item in plan.manual_input_status_updates:
            row = self._read_manual_input_row(item)
            try:
                validated = validate_manual_input(row, input_fields=manual_input_fields_from_headers(self.headers["MANUAL_INPUT"]))
            except SchemaValidationError:
                raise TransactionDataError("MANUAL_INPUT row validation failed") from None
            if (validated["manual_input_id"] != item.manual_input_id
                    or validated["snapshot_hash"] != item.snapshot_hash
                    or row.get("status") != "SUBMITTED"):
                raise TransactionDataError("MANUAL_INPUT row identity, status or snapshot changed before commit")
            if self._manual_input_payload_hash(row) != item.snapshot_hash:
                raise TransactionDataError("MANUAL_INPUT payload no longer matches its submitted snapshot")
            try:
                parse_explicit_timestamp(row.get("submitted_at_utc"), "submitted_at_utc")
            except SchemaValidationError:
                raise TransactionDataError("MANUAL_INPUT submitted_at_utc is invalid") from None

    def _requests(self, plan: TransactionPlan, marker: Sequence[str]) -> list[dict[str, Any]]:
        requests = []
        for op in sorted(plan.appends, key=lambda item: item.tab_name):
            requests.append({"appendCells": {"sheetId": self.sheet_ids[op.tab_name], "rows": _cells(op.rows), "fields": "userEnteredValue"}})
        for op in sorted(plan.updates, key=lambda item: item.tab_name):
            requests.append({"updateCells": {
                "start": {"sheetId": self.sheet_ids[op.tab_name], "rowIndex": op.start_row_index, "columnIndex": op.start_column_index},
                "rows": _cells(op.rows), "fields": "userEnteredValue",
            }})
        status_column = self.headers["MANUAL_INPUT"].index("status") if plan.manual_input_status_updates else None
        for item in sorted(plan.manual_input_status_updates, key=lambda value: value.row_index):
            requests.append({"updateCells": {
                "start": {"sheetId": self.sheet_ids["MANUAL_INPUT"], "rowIndex": item.row_index, "columnIndex": status_column},
                "rows": _cells([[item.new_status]]), "fields": "userEnteredValue",
            }})
        requests.append({"appendCells": {"sheetId": self.sheet_ids[TRANSACTION_TAB], "rows": _cells([marker]), "fields": "userEnteredValue"}})
        return requests

    def _verify(self, plan: TransactionPlan, marker: Sequence[str], tx_id: str) -> bool:
        self._check_headers(plan)
        tx_rows = self._read_transactions()
        actual_marker = self._find_marker(tx_rows, tx_id)
        if actual_marker is None:
            for op in plan.appends:
                rows = self.client.read_values(op.readback_range)
                if not rows or tuple(rows[0]) != self.headers[op.tab_name]:
                    raise TransactionDataError(f"header schema mismatch in tab {op.tab_name}")
                width = len(self.headers[op.tab_name])
                keys = {row[op.key_column_index] for row in op.rows}
                for row in rows[1:]:
                    if len(row) > width:
                        raise TransactionDataError(f"tab {op.tab_name} contains a row wider than its schema")
                    if _pad(row, width)[op.key_column_index] in keys:
                        raise TransactionIntegrityError("append data exists without its atomic transaction marker")
            for item in plan.manual_input_status_updates:
                row = self._read_manual_input_row(item)
                if (row.get("manual_input_id") != item.manual_input_id
                        or row.get("snapshot_hash") != item.snapshot_hash
                        or self._manual_input_payload_hash(row) != item.snapshot_hash):
                    raise TransactionIntegrityError("MANUAL_INPUT identity/snapshot changed without transaction marker")
                if row.get("status") == item.new_status:
                    raise TransactionIntegrityError("MANUAL_INPUT status changed without atomic transaction marker")
                if row.get("status") != "SUBMITTED":
                    raise TransactionIntegrityError("MANUAL_INPUT status changed unexpectedly without transaction marker")
            return False
        if _pad(actual_marker, len(marker)) != tuple(marker):
            raise TransactionIntegrityError("transaction marker differs from expected write set")
        for op in plan.appends:
            rows = self.client.read_values(op.readback_range)
            if not rows or tuple(rows[0]) != self.headers[op.tab_name]:
                raise TransactionIntegrityError(f"append header changed during transaction in {op.tab_name}")
            width = len(self.headers[op.tab_name])
            for expected in op.rows:
                key = expected[op.key_column_index]
                if any(len(r) > width or any(value is not None and not isinstance(value, str) for value in r) for r in rows[1:]):
                    raise TransactionIntegrityError(f"append read-back contains values outside text schema in {op.tab_name}")
                matches = [r for r in rows[1:] if _pad(r, width)[op.key_column_index] == key]
                if len(matches) != 1 or _pad(matches[0], width) != tuple(expected):
                    raise TransactionIntegrityError(f"append read-back mismatch in tab {op.tab_name}")
        for op in plan.updates:
            actual = self.client.read_values(op.readback_range)
            expected = [tuple(row) for row in op.rows]
            normalized = [_pad(row, len(expected[0])) for row in actual]
            if normalized != expected:
                raise TransactionIntegrityError(f"projection read-back mismatch in tab {op.tab_name}")
        for item in plan.manual_input_status_updates:
            row = self._read_manual_input_row(item)
            if (row.get("manual_input_id") != item.manual_input_id
                    or row.get("snapshot_hash") != item.snapshot_hash
                    or row.get("status") != item.new_status
                    or self._manual_input_payload_hash(row) != item.snapshot_hash):
                raise TransactionIntegrityError("MANUAL_INPUT status/snapshot read-back mismatch")
            status_values = self.client.read_values(item.status_range)
            if not status_values or not status_values[0] or status_values[0][0] != item.new_status:
                raise TransactionIntegrityError("MANUAL_INPUT status cell read-back mismatch")
        return True

    def commit(self, plan: TransactionPlan) -> TransactionResult:
        self._validate_plan(plan)
        tx_id, write_hash, affected, _ = self._identity(plan)
        marker = self._marker(plan, tx_id, write_hash, affected)
        tx_rows = self._read_transactions()
        existing = self._find_marker(tx_rows, tx_id)
        if existing is not None:
            if _pad(existing, len(marker)) != marker:
                raise TransactionIntegrityError("existing transaction_id has a different marker")
            if self._verify(plan, marker, tx_id):
                return TransactionResult(tx_id, write_hash, already_committed=True)
            raise TransactionIntegrityError("existing marker has no complete write-set read-back")

        self._check_headers(plan)
        self._check_manual_inputs(tx_rows, plan)
        self._check_manual_input_snapshots(plan)
        self._check_append_keys(plan)
        try:
            self.client.batch_update(self._requests(plan, marker))
        except SheetsApiError as exc:
            if exc.status_code in DEFINITIVE_REJECTION_CODES:
                raise TransactionRejected("Sheets definitively rejected the transaction batch") from None
            try:
                if self._verify(plan, marker, tx_id):
                    return TransactionResult(tx_id, write_hash)
            except (TransactionDataError, TransactionIntegrityError):
                raise
            except Exception:
                raise TransactionOutcomeUnknown("Sheets batch outcome is unknown; no retry was attempted") from None
            raise TransactionOutcomeUnknown("Sheets batch outcome is unknown; no retry was attempted") from None

        try:
            verified = self._verify(plan, marker, tx_id)
        except (TransactionDataError, TransactionIntegrityError):
            raise
        except Exception:
            raise TransactionOutcomeUnknown("batch was accepted but read-after-write could not be completed") from None
        if not verified:
            raise TransactionIntegrityError("successful batch response has no complete read-after-write proof")
        return TransactionResult(tx_id, write_hash)
