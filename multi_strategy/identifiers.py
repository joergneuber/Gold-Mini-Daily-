"""Canonical identity helpers for the Sheets transaction boundary.

D3 event_id generation remains owned by the existing D3 specification/code.
manual_input_id is required from the submitted input and is never invented here.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Any

_SECRET_KEYS = {
    "access_token", "accesstoken", "api_key", "apikey", "authorization",
    "auth_token", "client_secret", "clientsecret", "password", "private_key",
    "privatekey", "refresh_token", "refreshtoken", "secret", "token", "id_token",
}


def _reject_binary_floats(value: Any) -> None:
    if isinstance(value, float):
        raise TypeError("Binary floating-point values are not allowed in canonical state data")
    if isinstance(value, Mapping):
        for item in value.values():
            _reject_binary_floats(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _reject_binary_floats(item)


def canonical_json_bytes(value: Any) -> bytes:
    _reject_binary_floats(value)
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def sha256_hex(value: Any) -> str:
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def require_stable_manual_input_id(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("manual_input_id must be supplied as a stable non-empty string")
    return value.strip()


def require_event_id(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("event_id must be supplied by the D3 identity layer")
    return value.strip()


def redact_secrets(value: Any) -> Any:
    """Return a recursively redacted copy; never mutate the caller's payload."""
    if isinstance(value, Mapping):
        result = {}
        for key, item in value.items():
            normalized = str(key).strip().casefold()
            if normalized in _SECRET_KEYS or any(normalized.endswith("_" + suffix) for suffix in _SECRET_KEYS):
                result[str(key)] = "[REDACTED]"
            else:
                result[str(key)] = redact_secrets(item)
        return result
    if isinstance(value, list):
        return [redact_secrets(item) for item in value]
    if isinstance(value, tuple):
        return [redact_secrets(item) for item in value]
    return value


def redacted_payload_and_hash(payload: Mapping[str, Any]) -> tuple[dict[str, Any], str]:
    redacted = redact_secrets(payload)
    if not isinstance(redacted, dict):
        raise ValueError("payload must be a JSON object")
    return redacted, hashlib.sha256(canonical_json_bytes(redacted)).hexdigest()


def stable_transaction_id(
    *,
    manual_input_ids: Sequence[str],
    event_ids: Sequence[str],
    write_set_hash: str,
    schema_version: str,
) -> str:
    """Derive a retry-stable transaction identity from its complete write set."""
    inputs = sorted({require_stable_manual_input_id(item) for item in manual_input_ids})
    events = sorted({require_event_id(item) for item in event_ids})
    if not inputs and not events:
        raise ValueError("A transaction must reference at least one manual input or event")
    if not isinstance(write_set_hash, str) or len(write_set_hash) != 64:
        raise ValueError("write_set_hash must be a SHA-256 hex digest")
    try:
        int(write_set_hash, 16)
    except ValueError as exc:
        raise ValueError("write_set_hash must be a SHA-256 hex digest") from exc
    if not isinstance(schema_version, str) or not schema_version.strip():
        raise ValueError("schema_version must be non-empty")
    material = {
        "identity_version": "transaction-id-v1",
        "manual_input_ids": inputs,
        "event_ids": events,
        "write_set_hash": write_set_hash.lower(),
        "schema_version": schema_version.strip(),
    }
    return "tx_" + hashlib.sha256(canonical_json_bytes(material)).hexdigest()
