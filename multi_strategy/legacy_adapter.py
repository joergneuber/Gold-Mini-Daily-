"""Normalize legacy live-strategy status dictionaries without generating events.

This adapter is deliberately a one-way observation boundary. It does not
import legacy modules, call data providers, assign trade IDs, or create D3/D4
event IDs. Legacy float prices and missing source timestamps remain explicit
readiness blockers.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from .schemas import SchemaValidationError, parse_explicit_timestamp
from .strategy_registry import ImplementationState, get_strategy


@dataclass(frozen=True)
class LegacyStatusObservation:
    strategy_id: str
    status: str
    direction: str
    action: str
    source_status: str | None
    source_signal: str | None
    source_timestamp_utc: str | None
    snapshot_timestamp_utc: str | None = None
    entry: Any = None
    stop: Any = None
    tp1: Any = None
    tp2: Any = None
    crv1: Any = None
    crv2: Any = None
    legacy_event_type: str | None = None
    legacy_event_id: str | None = None
    price_representation: str = "NONE"
    production_eligible: bool = False
    reasons: tuple[str, ...] = ()


def _timestamp(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return parse_explicit_timestamp(value, "source_timestamp")
    except SchemaValidationError:
        return None


def _price_representation(values: tuple[Any, ...]) -> str:
    present = [value for value in values if value is not None]
    if not present:
        return "NONE"
    if all(isinstance(value, str) for value in present):
        return "EXACT_DECIMAL_STRING"
    if all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in present):
        return "LEGACY_NUMERIC"
    return "MIXED"


def normalize_legacy_status(
    strategy_id: str,
    raw_status: Mapping[str, Any] | None,
    *,
    snapshot_timestamp_utc: str | None = None,
) -> LegacyStatusObservation:
    definition = get_strategy(strategy_id)
    if definition.implementation_state is not ImplementationState.LIVE_MONOLITHIC or not definition.live_entrypoint:
        return LegacyStatusObservation(
            strategy_id=strategy_id,
            status="BLOCKED",
            direction="NONE",
            action="NONE",
            source_status=None,
            source_signal=None,
            source_timestamp_utc=None,
            reasons=("no production live entrypoint exists for this strategy",),
        )

    if not isinstance(raw_status, Mapping):
        return LegacyStatusObservation(
            strategy_id=strategy_id, status="DATA_ERROR", direction="NONE", action="NONE",
            source_status=None, source_signal=None, source_timestamp_utc=None,
            reasons=("legacy status payload is not an object",),
        )

    source_status = raw_status.get("status")
    source_signal = raw_status.get("signal")
    alert = raw_status.get("_alert_event")
    alert = alert if isinstance(alert, Mapping) else {}
    event_type = alert.get("event") if isinstance(alert.get("event"), str) else None
    legacy_event_id = alert.get("event_id") if isinstance(alert.get("event_id"), str) else None
    # Snapshot time is observation metadata, never a substitute for the
    # strategy bar/event time. Keep both timestamps distinct.
    timestamp = _timestamp(alert.get("zeit"))
    snapshot_timestamp = _timestamp(snapshot_timestamp_utc)

    if source_status == "keine_daten":
        return LegacyStatusObservation(
            strategy_id=strategy_id, status="DATA_ERROR", direction="NONE", action="NONE",
            source_status=source_status, source_signal=source_signal, source_timestamp_utc=timestamp,
            legacy_event_type=event_type, legacy_event_id=legacy_event_id,
            reasons=("legacy strategy returned keine_daten",),
        )

    action = "NONE"
    status = "NO_SETUP"
    direction = "NONE"
    values: Mapping[str, Any] = {}

    if source_status == "offen" and isinstance(source_signal, str) and source_signal in {"KAUF", "HALTEN"}:
        status = "READY"
        direction = "LONG"
        action = "ENTRY" if source_signal == "KAUF" else "HOLD"
        values = raw_status
    elif source_status == "keine_position" and source_signal == "VERKAUF":
        if not alert or event_type != "STOP":
            return LegacyStatusObservation(
                strategy_id=strategy_id, status="DATA_ERROR", direction="NONE", action="NONE",
                source_status=source_status, source_signal=source_signal, source_timestamp_utc=timestamp,
                legacy_event_type=event_type, legacy_event_id=legacy_event_id,
                reasons=("legacy VERKAUF has no matching STOP alert payload",),
            )
        status = "READY"
        direction = "LONG"
        action = "EXIT"
        values = alert
    elif source_status == "keine_position" and source_signal == "KEIN_SIGNAL":
        status = "NO_SETUP"
        direction = "NONE"
        if event_type == "PREPARE":
            action = "PREPARE"
            values = alert
        else:
            values = raw_status.get("vorschau") if isinstance(raw_status.get("vorschau"), Mapping) else {}
    else:
        return LegacyStatusObservation(
            strategy_id=strategy_id, status="DATA_ERROR", direction="NONE", action="NONE",
            source_status=source_status if isinstance(source_status, str) else None,
            source_signal=source_signal if isinstance(source_signal, str) else None,
            source_timestamp_utc=timestamp,
            legacy_event_type=event_type, legacy_event_id=legacy_event_id,
            reasons=("unrecognized legacy status/signal combination",),
        )

    entry = values.get("einstieg", values.get("hypothetischer_einstieg"))
    stop = values.get("stop")
    tp1 = values.get("tp1")
    tp2 = values.get("tp2")
    crv1 = values.get("tp1_crv")
    crv2 = values.get("tp2_crv")
    representation = _price_representation((entry, stop, tp1, tp2, crv1, crv2))

    reasons = ["strategy_version and management_profile_id are not assigned/approved"]
    if timestamp is None:
        reasons.append("explicit source-bar/event timestamp is missing")
    if representation != "EXACT_DECIMAL_STRING":
        reasons.append("legacy source uses numeric float values; exact decimal-string provenance is not established")
    if not definition.ready_for_event_production:
        reasons.append("strategy registry marks this strategy as provisional")

    return LegacyStatusObservation(
        strategy_id=strategy_id,
        status=status,
        direction=direction,
        action=action,
        source_status=source_status,
        source_signal=source_signal,
        source_timestamp_utc=timestamp,
        snapshot_timestamp_utc=snapshot_timestamp,
        entry=entry,
        stop=stop,
        tp1=tp1,
        tp2=tp2,
        crv1=crv1,
        crv2=crv2,
        legacy_event_type=event_type,
        legacy_event_id=legacy_event_id,
        price_representation=representation,
        production_eligible=False,
        reasons=tuple(reasons),
    )
