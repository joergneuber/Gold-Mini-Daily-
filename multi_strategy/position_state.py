"""Pure, fail-closed position lifecycle primitives for manual fill replay.

This module deliberately does not infer instrument precision, order state,
execution costs, FX, strategy rules, or external identifiers. It records each
actual fill independently and keeps the D1 first-fill snapshot immutable.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation, localcontext
from typing import Any, Mapping

from .identifiers import canonical_json_bytes, redacted_payload_and_hash, require_event_id
from .schemas import SchemaValidationError, parse_explicit_timestamp


class PositionReplayError(ValueError):
    """Raised when an event cannot be safely applied to a position."""


@dataclass(frozen=True)
class EntrySnapshot:
    first_fill_event_id: str
    event_timestamp_utc: str
    quantity: str
    price: str
    payload_json: str
    payload_sha256: str


@dataclass(frozen=True)
class FillRecord:
    event_id: str
    side: str
    event_timestamp_utc: str
    quantity: str
    price: str
    payload_sha256: str


@dataclass(frozen=True)
class PositionState:
    position_id: str
    lifecycle: str = "OPEN"
    entry_snapshot: EntrySnapshot | None = None
    fills: tuple[FillRecord, ...] = ()
    stop_trigger_event_ids: tuple[str, ...] = ()
    data_error: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.position_id, str) or not self.position_id.strip():
            raise PositionReplayError("position_id must be a non-empty string")
        if not isinstance(self.lifecycle, str) or self.lifecycle not in {"OPEN", "CLOSING", "CLOSED"}:
            raise PositionReplayError("position lifecycle must be OPEN, CLOSING or CLOSED")
        if not isinstance(self.data_error, bool):
            raise PositionReplayError("data_error must be a boolean")
        if not isinstance(self.fills, tuple) or not isinstance(self.stop_trigger_event_ids, tuple):
            raise PositionReplayError("position event collections must be immutable tuples")
        if any(not isinstance(item, FillRecord) for item in self.fills):
            raise PositionReplayError("position fills must contain FillRecord values")
        if self.entry_snapshot is not None and not isinstance(self.entry_snapshot, EntrySnapshot):
            raise PositionReplayError("entry_snapshot must be an EntrySnapshot")
        if any(not isinstance(item, str) or not item.strip() for item in self.stop_trigger_event_ids):
            raise PositionReplayError("stop trigger event IDs must be non-empty strings")
        if len({item.event_id for item in self.fills}) != len(self.fills):
            raise PositionReplayError("position fill event IDs must be unique")
        entry_fills = [item for item in self.fills if item.side == "ENTRY"]
        exit_fills = [item for item in self.fills if item.side == "EXIT"]
        if any(
            not isinstance(item.event_id, str) or not item.event_id.strip()
            or not isinstance(item.side, str) or item.side not in {"ENTRY", "EXIT"}
            for item in self.fills
        ):
            raise PositionReplayError("position contains malformed fill identity or side")
        if bool(entry_fills) != (self.entry_snapshot is not None):
            raise PositionReplayError("D1 entry snapshot must exist exactly when an actual entry fill exists")
        if entry_fills:
            first = entry_fills[0]
            snapshot = self.entry_snapshot
            if (
                snapshot.first_fill_event_id != first.event_id
                or snapshot.event_timestamp_utc != first.event_timestamp_utc
                or snapshot.quantity != first.quantity
                or snapshot.price != first.price
                or snapshot.payload_sha256 != first.payload_sha256
            ):
                raise PositionReplayError("D1 entry snapshot does not match the first actual entry fill")
        if len(set(self.stop_trigger_event_ids)) != len(self.stop_trigger_event_ids):
            raise PositionReplayError("stop trigger event IDs must be unique")
        if self.stop_trigger_event_ids and self.lifecycle != "CLOSING":
            raise PositionReplayError("a triggered position must remain CLOSING until actual exit fills complete")
        if exit_fills:
            entered = _sum_exact([_positive_decimal(item.quantity, "entry quantity") for item in entry_fills])
            exited = _sum_exact([_positive_decimal(item.quantity, "exit quantity") for item in exit_fills])
            if exited > entered:
                raise PositionReplayError("exit fills exceed the total actual entry-filled quantity")
            if exited == entered and self.lifecycle != "CLOSED":
                raise PositionReplayError("fully exited position must have CLOSED lifecycle")
            if exited < entered and self.lifecycle != "CLOSING":
                raise PositionReplayError("partially exited position must have CLOSING lifecycle")
        elif self.lifecycle == "CLOSED":
            raise PositionReplayError("CLOSED position requires actual exit fills")
        if self.lifecycle == "OPEN" and (exit_fills or self.stop_trigger_event_ids):
            raise PositionReplayError("OPEN position cannot contain exit processing")


def _positive_decimal(value: Any, field: str) -> Decimal:
    if not isinstance(value, str) or not value.strip():
        raise PositionReplayError(f"{field} must be an exact decimal string")
    try:
        number = Decimal(value.strip())
    except InvalidOperation:
        raise PositionReplayError(f"{field} must be a valid decimal string") from None
    if not number.is_finite() or number <= 0:
        raise PositionReplayError(f"{field} must be finite and greater than zero")
    return number


def _normalized_decimal(value: Decimal) -> str:
    rendered = format(value, "f")
    if "." in rendered:
        rendered = rendered.rstrip("0").rstrip(".")
    return "0" if rendered in {"", "-0"} else rendered


def _sum_exact(values: list[Decimal]) -> Decimal:
    if not values:
        return Decimal("0")
    precision = max(len(value.as_tuple().digits) + abs(value.as_tuple().exponent) for value in values)
    precision += len(str(len(values))) + 4
    with localcontext() as context:
        context.prec = max(context.prec, precision)
        total = Decimal("0")
        for value in values:
            total += value
        return total


def _event_payload(payload: Mapping[str, Any]) -> tuple[str, str]:
    if not isinstance(payload, Mapping):
        raise PositionReplayError("fill payload must be an object")
    try:
        redacted, digest = redacted_payload_and_hash(payload)
        return canonical_json_bytes(redacted).decode("utf-8"), digest
    except (TypeError, ValueError) as exc:
        raise PositionReplayError("fill payload is not canonical JSON data") from exc


def _fill_content(record: FillRecord) -> tuple[Any, ...]:
    return (
        record.side, record.event_timestamp_utc, record.quantity,
        record.price, record.payload_sha256,
    )


def apply_fill(
    state: PositionState,
    *,
    event_id: str,
    side: str,
    event_timestamp: str,
    quantity: str,
    price: str,
    payload: Mapping[str, Any],
) -> PositionState:
    """Apply one actual fill; never merge distinct partial execution records."""
    if not isinstance(state, PositionState):
        raise PositionReplayError("state must be a PositionState")
    try:
        event_key = require_event_id(event_id)
        timestamp = parse_explicit_timestamp(event_timestamp, "event_timestamp")
    except (ValueError, SchemaValidationError) as exc:
        raise PositionReplayError("fill identity or timestamp is invalid") from exc
    if not isinstance(side, str) or side not in {"ENTRY", "EXIT"}:
        raise PositionReplayError("fill side must be ENTRY or EXIT")
    qty = _positive_decimal(quantity, "quantity")
    px = _positive_decimal(price, "price")
    payload_json, payload_hash = _event_payload(payload)
    record = FillRecord(
        event_id=event_key,
        side=side,
        event_timestamp_utc=timestamp,
        quantity=_normalized_decimal(qty),
        price=_normalized_decimal(px),
        payload_sha256=payload_hash,
    )

    for existing in state.fills:
        if existing.event_id == event_key:
            if _fill_content(existing) != _fill_content(record):
                raise PositionReplayError("event_id reused for different fill content")
            return state

    if state.lifecycle == "CLOSED":
        raise PositionReplayError("a CLOSED position cannot accept additional fills")
    entry_fills = [item for item in state.fills if item.side == "ENTRY"]
    exit_fills = [item for item in state.fills if item.side == "EXIT"]

    if side == "ENTRY":
        if exit_fills or state.lifecycle != "OPEN":
            raise PositionReplayError("entry fill cannot be added after exit processing started")
        snapshot = state.entry_snapshot
        if snapshot is None:
            snapshot = EntrySnapshot(
                first_fill_event_id=event_key,
                event_timestamp_utc=timestamp,
                quantity=record.quantity,
                price=record.price,
                payload_json=payload_json,
                payload_sha256=payload_hash,
            )
        next_state = replace(state, entry_snapshot=snapshot, fills=state.fills + (record,))
        return next_state

    if not entry_fills:
        raise PositionReplayError("exit fill cannot exist before an actual entry fill")
    entered = _sum_exact([_positive_decimal(item.quantity, "entry quantity") for item in entry_fills])
    exited = _sum_exact([_positive_decimal(item.quantity, "exit quantity") for item in exit_fills])
    if exited + qty > entered:
        raise PositionReplayError("exit fills exceed the total actual entry-filled quantity")
    new_exited = _sum_exact([exited, qty])
    lifecycle = "CLOSED" if new_exited == entered else "CLOSING"
    return replace(state, lifecycle=lifecycle, fills=state.fills + (record,))


def apply_stop_trigger(state: PositionState, *, event_id: str) -> PositionState:
    """Record a trigger and move OPEN to CLOSING; a trigger is never a fill."""
    if not isinstance(state, PositionState):
        raise PositionReplayError("state must be a PositionState")
    try:
        key = require_event_id(event_id)
    except ValueError as exc:
        raise PositionReplayError("stop trigger event identity is invalid") from exc
    if state.lifecycle == "CLOSED":
        raise PositionReplayError("a CLOSED position cannot receive a stop trigger")
    if key in state.stop_trigger_event_ids:
        return state
    if not any(item.side == "ENTRY" for item in state.fills):
        raise PositionReplayError("stop trigger cannot precede an actual entry fill")
    return replace(
        state,
        lifecycle="CLOSING",
        stop_trigger_event_ids=state.stop_trigger_event_ids + (key,),
    )


def apply_data_error(state: PositionState) -> PositionState:
    """Mark replay health without changing the OPEN/CLOSING/CLOSED lifecycle."""
    if not isinstance(state, PositionState):
        raise PositionReplayError("state must be a PositionState")
    return replace(state, data_error=True)


def fill_totals(state: PositionState) -> dict[str, str]:
    """Return exact filled-quantity totals; does not infer order remainder."""
    if not isinstance(state, PositionState):
        raise PositionReplayError("state must be a PositionState")
    entries = _sum_exact([
        _positive_decimal(item.quantity, "entry quantity") for item in state.fills if item.side == "ENTRY"
    ])
    exits = _sum_exact([
        _positive_decimal(item.quantity, "exit quantity") for item in state.fills if item.side == "EXIT"
    ])
    return {"Q_filled_entry": _normalized_decimal(entries), "Q_filled_exit": _normalized_decimal(exits)}
