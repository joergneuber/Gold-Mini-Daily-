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
from .schemas import parse_explicit_timestamp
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
class TransactionPlan:
    manual_input_ids: tuple[str, ...]
    input_snapshot_hashes: Mapping[str, str]
    event_ids: tuple[str, ...]
    schema_version: str
    replay_version: str
    created_at_utc: str
    appends: tuple[AppendRows, ...] = ()
    updates: tuple[UpdateCells, ...] = ()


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
        self.client = client
        self.sheet_ids = dict(sheet_ids)
        self.headers = {name: tuple(values) for name, values in expected_headers.items()}

    def _validate_plan(self, plan: TransactionPlan) -> None:
        if not isinstance(plan, TransactionPlan) or not (plan.manual_input_ids or plan.event_ids):
            raise TransactionDataError("transaction must reference at least one manual input or event")
        if not plan.appends:
            raise TransactionDataError("every state transaction must append an immutable event, audit, outbox, or quarantine record")
        if len(set(plan.manual_input_ids)) != len(plan.manual_input_ids) or len(set(plan.event_ids)) != len(plan.event_ids):
            raise TransactionDataError("manual_input_ids and event_ids must be unique")
        for item in plan.manual_input_ids:
            require_stable_manual_input_id(item)
        for item in plan.event_ids:
            require_event_id(item)
        if set(plan.input_snapshot_hashes) != set(plan.manual_input_ids):
            raise TransactionDataError("each manual_input_id must have exactly one snapshot hash")
        if not all(_sha256(value) for value in plan.input_snapshot_hashes.values()):
            raise TransactionDataError("input snapshot hashes must be SHA-256 digests")
        if not plan.schema_version or not plan.replay_version:
            raise TransactionDataError("schema_version and replay_version are required")
        parse_explicit_timestamp(plan.created_at_utc, "created_at_utc")
        touched: set[str] = set()
        for op in plan.appends:
            if op.tab_name not in APPEND_ONLY_TABS or op.tab_name in touched:
                raise TransactionDataError(f"append not permitted or duplicate operation for {op.tab_name}")
            touched.add(op.tab_name)
            rows = _validate_rows(op.rows, f"append rows for {op.tab_name}")
            header = self.headers.get(op.tab_name)
            if not header or any(len(row) != len(header) for row in rows):
                raise TransactionDataError(f"append rows do not match versioned header for {op.tab_name}")
            if not isinstance(op.key_column_index, int) or not 0 <= op.key_column_index < len(header):
                raise TransactionDataError("append key_column_index is outside the tab schema")
            if op.tab_name == "EVENTS" and not {row[op.key_column_index] for row in rows}.issubset(set(plan.event_ids)):
                raise TransactionDataError("EVENTS append keys must be included in the transaction event_ids")
            keys = [row[op.key_column_index] for row in rows]
            if any(not key for key in keys) or len(set(keys)) != len(keys):
                raise TransactionDataError("append keys must be non-empty and unique")
            if _tab_from_range(op.readback_range) != op.tab_name or op.tab_name not in self.sheet_ids:
                raise TransactionDataError(f"append tab or readback range is invalid for {op.tab_name}")
        for op in plan.updates:
            if op.tab_name not in PROJECTION_TABS or op.tab_name in touched:
                raise TransactionDataError(f"update not permitted or duplicate operation for {op.tab_name}")
            touched.add(op.tab_name)
            _validate_rows(op.rows, f"update rows for {op.tab_name}")
            if op.start_row_index < 1 or op.start_column_index < 0:
                raise TransactionDataError("updates may not overwrite header row or use negative columns")
            if not self.headers.get(op.tab_name) or op.tab_name not in self.sheet_ids:
                raise TransactionDataError(f"missing header schema or sheetId for {op.tab_name}")
            _check_update_range(op)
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
            "headers": {name: self.headers[name] for name in sorted({op.tab_name for op in (*plan.appends, *plan.updates)})},
        }

    def _identity(self, plan: TransactionPlan) -> tuple[str, str, tuple[str, ...], tuple[str, ...]]:
        write_hash = hashlib.sha256(canonical_json_bytes(self._write_set(plan))).hexdigest()
        affected = tuple(sorted({op.tab_name for op in (*plan.appends, *plan.updates)} | {TRANSACTION_TAB}))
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
        for tab in sorted({op.tab_name for op in (*plan.appends, *plan.updates)}):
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
                if len(row) > len(header):
                    raise TransactionDataError(f"tab {op.tab_name} contains a row wider than its schema")
                key = _pad(row, len(header))[op.key_column_index]
                if not key:
                    raise TransactionDataError(f"tab {op.tab_name} contains a row without its identity key")
                keys.append(key)
            if len(keys) != len(set(keys)) or set(keys).intersection(row[op.key_column_index] for row in op.rows):
                raise TransactionDataError(f"append key already exists or is duplicated in tab {op.tab_name}")

    def _requests(self, plan: TransactionPlan, marker: Sequence[str]) -> list[dict[str, Any]]:
        requests = []
        for op in sorted(plan.appends, key=lambda item: item.tab_name):
            requests.append({"appendCells": {"sheetId": self.sheet_ids[op.tab_name], "rows": _cells(op.rows), "fields": "userEnteredValue"}})
        for op in sorted(plan.updates, key=lambda item: item.tab_name):
            requests.append({"updateCells": {
                "start": {"sheetId": self.sheet_ids[op.tab_name], "rowIndex": op.start_row_index, "columnIndex": op.start_column_index},
                "rows": _cells(op.rows), "fields": "userEnteredValue",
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
                matches = [r for r in rows[1:] if len(r) <= width and _pad(r, width)[op.key_column_index] == key]
                if len(matches) != 1 or _pad(matches[0], width) != tuple(expected):
                    raise TransactionIntegrityError(f"append read-back mismatch in tab {op.tab_name}")
        for op in plan.updates:
            actual = self.client.read_values(op.readback_range)
            expected = [tuple(row) for row in op.rows]
            normalized = [_pad(row, len(expected[0])) for row in actual]
            if normalized != expected:
                raise TransactionIntegrityError(f"projection read-back mismatch in tab {op.tab_name}")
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
