"""Structural validators for manual inputs and D4 event envelopes.

Instrument-specific numeric scales, event enums, and D3 event-ID derivation
remain intentionally unresolved until the project source model is reconciled.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import re
from typing import Any, Iterable, Mapping

from .identifiers import (
    manual_event_id,
    redacted_payload_and_hash,
    redact_secrets,
    require_event_id,
    require_stable_manual_input_id,
)

REQUIRED_EVENT_FIELDS = (
    "schema_version",
    "event_id",
    "event_type",
    "event_timestamp",
    "ingest_timestamp",
    "source",
    "scope",
    "payload",
)


class SchemaValidationError(ValueError):
    pass


MANUAL_INPUT_METADATA_FIELDS = {
    "manual_input_id",
    "snapshot_hash",
    "submitted_at_utc",
    "status",
}


def manual_input_fields_from_headers(headers: Iterable[str]) -> tuple[str, ...]:
    names = tuple(headers)
    if not names or any(not isinstance(name, str) or not name.strip() for name in names):
        raise SchemaValidationError("MANUAL_INPUT headers must be non-empty strings")
    if len(set(names)) != len(names):
        raise SchemaValidationError("MANUAL_INPUT headers must be unique")
    return tuple(sorted(name for name in names if name not in MANUAL_INPUT_METADATA_FIELDS))


def parse_explicit_timestamp(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise SchemaValidationError(f"{field_name} must be a timestamp string with an explicit timezone")
    raw = value.strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})", raw):
        raise SchemaValidationError(f"{field_name} must use RFC-3339 with an explicit timezone")
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as exc:
        raise SchemaValidationError(f"{field_name} is not a valid ISO-8601 timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise SchemaValidationError(f"{field_name} must include an explicit timezone")
    return parsed.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def parse_decimal_string(value: Any, field_name: str) -> Decimal:
    if not isinstance(value, str) or not value.strip():
        raise SchemaValidationError(f"{field_name} must be supplied as an exact decimal string")
    try:
        result = Decimal(value.strip())
    except InvalidOperation as exc:
        raise SchemaValidationError(f"{field_name} is not a valid decimal string") from exc
    if not result.is_finite():
        raise SchemaValidationError(f"{field_name} must be finite")
    return result


def validate_manual_input(
    row: Mapping[str, Any],
    *,
    input_fields: Iterable[str],
) -> dict[str, Any]:
    """Validate a submitted row and fingerprint its exact user-input snapshot.

    The field list must come from the versioned MANUAL_INPUT header schema;
    this function does not guess which columns are booking-relevant.
    """
    if not isinstance(row, Mapping):
        raise SchemaValidationError("manual input must be an object")
    manual_input_id = require_stable_manual_input_id(row.get("manual_input_id"))
    if row.get("status") != "SUBMITTED":
        raise SchemaValidationError("only MANUAL_INPUT rows with status SUBMITTED may be processed")
    fields = tuple(input_fields)
    if not fields or any(not isinstance(field, str) or not field for field in fields):
        raise SchemaValidationError("a non-empty versioned input_fields list is required")
    missing = [field for field in fields if field not in row]
    if missing:
        raise SchemaValidationError("manual input is missing schema fields: " + ", ".join(missing))
    payload = {field: row[field] for field in fields}
    redacted_payload, snapshot_hash = redacted_payload_and_hash(payload)
    if redacted_payload != payload:
        raise SchemaValidationError("MANUAL_INPUT schema may not contain secret-like fields")
    supplied_hash = row.get("snapshot_hash")
    if supplied_hash not in (None, ""):
        if not isinstance(supplied_hash, str) or supplied_hash.casefold() != snapshot_hash:
            raise SchemaValidationError("manual input snapshot_hash does not match the submitted input snapshot")
    return {
        "manual_input_id": manual_input_id,
        "snapshot_hash": snapshot_hash,
        "payload": redacted_payload,
    }


def validate_event_envelope(
    event: Mapping[str, Any],
    *,
    supported_event_types: Iterable[str] | None = None,
) -> dict[str, Any]:
    if not isinstance(event, Mapping):
        raise SchemaValidationError("event must be an object")
    if supported_event_types is None:
        raise SchemaValidationError("a versioned supported_event_types allowlist is required")
    if isinstance(supported_event_types, (str, bytes)):
        raise SchemaValidationError("supported_event_types must be a non-empty string allowlist")
    try:
        supported_values = tuple(supported_event_types)
    except TypeError:
        raise SchemaValidationError("supported_event_types must be a non-empty string allowlist") from None
    if not supported_values or any(not isinstance(item, str) or not item.strip() for item in supported_values):
        raise SchemaValidationError("supported_event_types must be a non-empty string allowlist")
    supported = frozenset(supported_values)
    # Redact the complete envelope, not only payload: secrets can otherwise
    # leak through scope or unrecognized extension fields before persistence.
    safe_event = redact_secrets(event)
    missing = [field for field in REQUIRED_EVENT_FIELDS if field not in safe_event]
    if missing:
        raise SchemaValidationError("event is missing required fields: " + ", ".join(missing))
    schema_version = safe_event["schema_version"]
    event_type = safe_event["event_type"]
    source = safe_event["source"]
    if not isinstance(schema_version, str) or not schema_version.strip():
        raise SchemaValidationError("schema_version must be non-empty")
    if not isinstance(event_type, str) or not event_type.strip():
        raise SchemaValidationError("event_type must be non-empty")
    if event_type not in supported:
        raise SchemaValidationError("event_type is not supported by this schema version")
    if not isinstance(source, str) or not source.strip():
        raise SchemaValidationError("source must be non-empty")
    scope = safe_event["scope"]
    payload = safe_event["payload"]
    if not isinstance(scope, Mapping) or not scope:
        raise SchemaValidationError("scope must be a non-empty object")
    if not isinstance(payload, Mapping):
        raise SchemaValidationError("payload must be an object")
    event_id = require_event_id(safe_event["event_id"])
    event_timestamp = parse_explicit_timestamp(safe_event["event_timestamp"], "event_timestamp")
    ingest_timestamp = parse_explicit_timestamp(safe_event["ingest_timestamp"], "ingest_timestamp")
    redacted_payload, payload_sha256 = redacted_payload_and_hash(payload)
    manual_input_id = safe_event.get("manual_input_id")
    event_ordinal = safe_event.get("event_ordinal")
    if source == "manual_entry":
        try:
            manual_input_id = require_stable_manual_input_id(manual_input_id)
            expected_event_id = manual_event_id(
                schema_version=schema_version.strip(),
                manual_input_id=manual_input_id,
                event_type=event_type.strip(),
                event_timestamp=event_timestamp,
                event_ordinal=event_ordinal,
                scope=scope,
                payload=payload,
            )
        except (TypeError, ValueError) as exc:
            raise SchemaValidationError("manual event identity fields are invalid") from exc
        if event_id != expected_event_id:
            raise SchemaValidationError("event_id does not match the canonical D3 manual event identity")
    elif manual_input_id is not None:
        manual_input_id = require_stable_manual_input_id(manual_input_id)
    return {
        **dict(safe_event),
        "schema_version": schema_version.strip(),
        "event_id": event_id,
        "event_type": event_type.strip(),
        "event_timestamp": event_timestamp,
        "ingest_timestamp": ingest_timestamp,
        "source": source.strip(),
        "manual_input_id": manual_input_id,
        **({"event_ordinal": event_ordinal} if source == "manual_entry" else {}),
        "scope": dict(scope),
        "payload": redacted_payload,
        "payload_sha256": payload_sha256,
    }
