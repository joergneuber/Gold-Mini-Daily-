"""Deterministic ordering for the brokerless manual event-ingest path.

D4.6 permits broker sequence/order tie-breakers only for an explicitly
configured broker profile. This project path is manual-entry only, so those
fields are deliberately never consulted here.
"""
from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping
from typing import Any

from .identifiers import canonical_json_bytes, redacted_payload_and_hash, require_event_id
from .schemas import parse_explicit_timestamp


class EventOrderingError(ValueError):
    pass


def manual_event_order_key(event: Mapping[str, Any]) -> tuple[str, str, str]:
    """Return (event UTC, ingest UTC, sort-only digest) for a manual event.

    The final digest is only a deterministic tie-breaker. It is not an event
    identity, fill identity, deduplication key, or substitute for D3.
    """
    if not isinstance(event, Mapping):
        raise EventOrderingError("event must be an object")
    if event.get("source") != "manual_entry":
        raise EventOrderingError("manual event ordering only accepts source=manual_entry")
    try:
        event_id = require_event_id(event.get("event_id"))
        event_timestamp = parse_explicit_timestamp(event.get("event_timestamp"), "event_timestamp")
        ingest_timestamp = parse_explicit_timestamp(event.get("ingest_timestamp"), "ingest_timestamp")
        payload = event.get("payload")
        if not isinstance(payload, Mapping):
            raise EventOrderingError("event payload must be an object")
        redacted_payload, _ = redacted_payload_and_hash(payload)
        tie_material = {"event_id": event_id, "payload": redacted_payload}
        tie_digest = hashlib.sha256(canonical_json_bytes(tie_material)).hexdigest()
    except (TypeError, ValueError) as exc:
        raise EventOrderingError("event does not contain valid manual ordering fields") from exc
    return event_timestamp, ingest_timestamp, tie_digest


def sort_manual_events(events: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """Sort manual events by D4.6 UTC time and permitted manual-path tie-breaks."""
    materialized = list(events)
    for event in materialized:
        manual_event_order_key(event)  # fail closed before sorting
    return sorted(materialized, key=manual_event_order_key)
