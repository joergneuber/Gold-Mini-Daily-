"""Deterministic, read-only integrity preparation for the manual event log.

This module validates and orders immutable manual events. It does not apply
strategy rules, mutate positions, calculate portfolio risk or write Sheets.
"""
from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping
from typing import Any

from .identifiers import canonical_json_bytes
from .event_ordering import sort_manual_events
from .schemas import SchemaValidationError, validate_event_envelope


class EventReplayError(ValueError):
    """The event log cannot be replayed deterministically and safely."""


def _business_record(event: Mapping[str, Any]) -> dict[str, Any]:
    """Exclude ingest time only: a retry may be ingested later, but is the same event."""
    return {key: value for key, value in event.items() if key != "ingest_timestamp"}


def prepare_manual_event_replay(
    events: Iterable[Mapping[str, Any]],
    *,
    supported_event_types_by_schema: Mapping[str, Iterable[str]],
) -> dict[str, Any]:
    """Validate, deduplicate and deterministically order a manual event-log snapshot.

    Exact retries with the same D3 ID and same business record collapse to one
    event. Reuse of an event ID for different business content is an integrity
    error. The returned hashes are audit fingerprints, not transaction IDs.
    """
    if not isinstance(supported_event_types_by_schema, Mapping) or not supported_event_types_by_schema:
        raise EventReplayError("a non-empty schema-version event allowlist mapping is required")

    validated: list[dict[str, Any]] = []
    for raw in events:
        if not isinstance(raw, Mapping):
            raise EventReplayError("event log contains a non-object record")
        schema_version = raw.get("schema_version")
        if not isinstance(schema_version, str) or schema_version not in supported_event_types_by_schema:
            raise EventReplayError("event log contains an unsupported schema version")
        try:
            event = validate_event_envelope(
                raw,
                supported_event_types=supported_event_types_by_schema[schema_version],
            )
        except (SchemaValidationError, TypeError, ValueError) as exc:
            raise EventReplayError("event log contains an invalid event envelope") from exc
        validated.append(event)

    # Sort before deduplication so the retained retry has the earliest
    # normalized ingest timestamp, independent of source row order.
    candidates = sort_manual_events(validated)
    seen: dict[str, bytes] = {}
    duplicate_event_ids: list[str] = []
    ordered: list[dict[str, Any]] = []
    for event in candidates:
        event_id = event["event_id"]
        business_bytes = canonical_json_bytes(_business_record(event))
        previous = seen.get(event_id)
        if previous is not None:
            if previous != business_bytes:
                raise EventReplayError("event_id is reused for different immutable business content")
            duplicate_event_ids.append(event_id)
            continue
        seen[event_id] = business_bytes
        ordered.append(event)

    log_sha256 = hashlib.sha256(canonical_json_bytes([
        _business_record(event) for event in ordered
    ])).hexdigest()
    return {
        "replay_version": "manual-event-replay-v1",
        "events": ordered,
        "event_count": len(ordered),
        "duplicate_count": len(duplicate_event_ids),
        "duplicate_event_ids": duplicate_event_ids,
        "event_log_sha256": log_sha256,
    }
