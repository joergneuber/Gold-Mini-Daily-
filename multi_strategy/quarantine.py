"""Append-only quarantine primitives for invalid or ambiguous inputs.

This module prepares redacted records and identifies only provable retries.
It does not assign IDs, book events, or mutate MANUAL_INPUT/Sheets state.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .identifiers import redacted_payload_and_hash, require_stable_manual_input_id
from .schemas import parse_explicit_timestamp


class QuarantineValidationError(ValueError):
    pass


def build_quarantine_record(
    *,
    quarantine_id: str,
    schema_version: str,
    source: str,
    received_at: str,
    error_code: str,
    payload: Mapping[str, Any],
    scope: Mapping[str, Any] | None = None,
    manual_input_id: str | None = None,
    manual_execution_ref: str | None = None,
) -> dict[str, Any]:
    """Build a redacted append-only record; caller supplies its stable ID."""
    required = {
        "quarantine_id": quarantine_id,
        "schema_version": schema_version,
        "source": source,
        "error_code": error_code,
    }
    if any(not isinstance(value, str) or not value.strip() for value in required.values()):
        raise QuarantineValidationError("quarantine identity, schema, source and error code are required")
    if not isinstance(payload, Mapping):
        raise QuarantineValidationError("quarantine payload must be an object")
    if scope is not None and not isinstance(scope, Mapping):
        raise QuarantineValidationError("quarantine scope must be an object when supplied")
    if manual_input_id is not None:
        try:
            manual_input_id = require_stable_manual_input_id(manual_input_id)
        except ValueError as exc:
            raise QuarantineValidationError("manual_input_id is invalid") from exc
    if manual_execution_ref is not None and (
        not isinstance(manual_execution_ref, str) or not manual_execution_ref.strip()
    ):
        raise QuarantineValidationError("manual_execution_ref must be non-empty when supplied")
    clean_payload, payload_hash = redacted_payload_and_hash(payload)
    clean_scope = redacted_payload_and_hash(scope)[0] if scope is not None else None
    return {
        "quarantine_id": quarantine_id.strip(),
        "schema_version": schema_version.strip(),
        "source": source.strip(),
        "received_at": parse_explicit_timestamp(received_at, "received_at"),
        "error_code": error_code.strip(),
        "scope": clean_scope,
        "payload": clean_payload,
        "payload_sha256": payload_hash,
        "manual_input_id": manual_input_id,
        "manual_execution_ref": manual_execution_ref.strip() if manual_execution_ref is not None else None,
    }


def is_proven_quarantine_duplicate(
    existing: Mapping[str, Any], incoming: Mapping[str, Any]
) -> bool:
    """True only when source, schema, error, scope, payload and input identity match.

    Without a stable manual_input_id, matching payloads are not enough: both
    records must remain append-only and must not be auto-labelled duplicates.
    manual_execution_ref is deliberately not treated as globally unique. A
    changed schema, error classification or scope is a distinct quarantine
    outcome even when the submitted payload and manual_input_id are unchanged.
    """
    if not isinstance(existing, Mapping) or not isinstance(incoming, Mapping):
        raise QuarantineValidationError("quarantine records must be objects")

    def identity_parts(record: Mapping[str, Any]) -> tuple[str, str, str, str, str, str] | None:
        source = record.get("source")
        schema_version = record.get("schema_version")
        error_code = record.get("error_code")
        manual_id = record.get("manual_input_id")
        payload = record.get("payload")
        scope = record.get("scope")
        if (
            not isinstance(source, str) or not source.strip()
            or not isinstance(schema_version, str) or not schema_version.strip()
            or not isinstance(error_code, str) or not error_code.strip()
            or not manual_id
        ):
            return None
        if not isinstance(payload, Mapping):
            return None
        if scope is not None and not isinstance(scope, Mapping):
            return None
        try:
            stable_id = require_stable_manual_input_id(manual_id)
            redacted, digest = redacted_payload_and_hash(payload)
            if scope is None:
                scope_digest = "NO_SCOPE"
            else:
                clean_scope, scope_digest = redacted_payload_and_hash(scope)
        except (TypeError, ValueError):
            return None
        if redacted != dict(payload) or digest != record.get("payload_sha256"):
            return None
        if scope is not None and clean_scope != dict(scope):
            return None
        return (
            source.strip(), schema_version.strip(), error_code.strip(),
            scope_digest, digest, stable_id,
        )

    left = identity_parts(existing)
    right = identity_parts(incoming)
    return left is not None and left == right