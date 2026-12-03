"""Deterministic notification outbox primitives; no trading or broker actions."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any, Mapping

from .identifiers import canonical_json_bytes, redacted_payload_and_hash, require_event_id
from .schemas import parse_explicit_timestamp

OUTBOX_STATUSES = {"SENT", "FAILED", "SKIPPED_DUPLICATE"}
FAILURE_CLASSES = {"transient", "permanent", "unknown"}


class OutboxValidationError(ValueError):
    pass


@dataclass(frozen=True)
class OutboxMessage:
    outbox_message_id: str
    alert_type: str
    event_id: str
    recipient_id: str
    payload: Mapping[str, Any]
    payload_sha256: str
    created_at_utc: str


@dataclass(frozen=True)
class RecipientProfile:
    recipient_id: str
    recipient_type: str
    idempotent: bool
    status_query_supported: bool
    dedupe_key_field: str | None
    max_retries: int
    retry_horizon_seconds: int
    backoff_initial_seconds: int
    backoff_max_seconds: int
    jitter_enabled: bool


@dataclass(frozen=True)
class DeliveryReceipt:
    outbox_message_id: str
    recipient_id: str
    attempt_number: int
    attempted_at_utc: str
    status: str
    error_class: str | None = None
    error_code: str | None = None
    receipt_id: str | None = None
    dedupe_key: str | None = None
    delivery_unknown: bool = False
    manual_review: bool = False
    duplicate_of_message_id: str | None = None
    proof_receipt_id: str | None = None


def require_outbox_message_id(value: Any) -> str:
    if not isinstance(value, str) or not value.startswith("obx_") or len(value) != 68:
        raise OutboxValidationError("outbox_message_id must be an obx_ SHA-256 identifier")
    try:
        int(value[4:], 16)
    except ValueError as exc:
        raise OutboxValidationError("outbox_message_id must be an obx_ SHA-256 identifier") from exc
    return value


def outbox_message_id(alert_type: str, event_id: str, recipient_id: str) -> str:
    if not isinstance(alert_type, str) or not alert_type.strip():
        raise OutboxValidationError("alert_type must be non-empty")
    event_id = require_event_id(event_id)
    if not isinstance(recipient_id, str) or not recipient_id.strip():
        raise OutboxValidationError("recipient_id must be a stable non-empty identifier")
    material = {
        "identity_version": "outbox-id-v1",
        "alert_type": alert_type.strip(),
        "event_id": event_id,
        "recipient_id": recipient_id.strip(),
    }
    digest = hashlib.sha256(canonical_json_bytes(material)).hexdigest()
    return "obx_" + digest


def build_outbox_message(
    *, alert_type: str, event_id: str, recipient_id: str,
    payload: Mapping[str, Any], created_at_utc: str,
) -> OutboxMessage:
    clean_payload, payload_hash = redacted_payload_and_hash(payload)
    return OutboxMessage(
        outbox_message_id=outbox_message_id(alert_type, event_id, recipient_id),
        alert_type=alert_type.strip(),
        event_id=require_event_id(event_id),
        recipient_id=recipient_id.strip(),
        payload=clean_payload,
        payload_sha256=payload_hash,
        created_at_utc=parse_explicit_timestamp(created_at_utc, "created_at_utc"),
    )


def validate_outbox_message(message: OutboxMessage) -> OutboxMessage:
    if not isinstance(message, OutboxMessage):
        raise OutboxValidationError("outbox message has an invalid type")
    expected_id = outbox_message_id(message.alert_type, message.event_id, message.recipient_id)
    require_outbox_message_id(message.outbox_message_id)
    clean_payload, payload_hash = redacted_payload_and_hash(message.payload)
    if message.outbox_message_id != expected_id or payload_hash != message.payload_sha256:
        raise OutboxValidationError("outbox message identity or payload hash mismatch")
    return OutboxMessage(
        outbox_message_id=expected_id,
        alert_type=message.alert_type.strip(),
        event_id=require_event_id(message.event_id),
        recipient_id=message.recipient_id.strip(),
        payload=clean_payload,
        payload_sha256=payload_hash,
        created_at_utc=parse_explicit_timestamp(message.created_at_utc, "created_at_utc"),
    )


def compare_outbox_messages(existing: OutboxMessage, incoming: OutboxMessage) -> str:
    existing = validate_outbox_message(existing)
    incoming = validate_outbox_message(incoming)
    if existing.outbox_message_id != incoming.outbox_message_id:
        return "NEW"
    if existing.payload_sha256 != incoming.payload_sha256:
        raise OutboxValidationError("same outbox_message_id has a different payload hash")
    return "EXISTS_SAME"


def validate_recipient_profile(profile: RecipientProfile) -> None:
    if not isinstance(profile, RecipientProfile):
        raise OutboxValidationError("recipient profile has an invalid type")
    if (not isinstance(profile.recipient_id, str) or not isinstance(profile.recipient_type, str)
            or not profile.recipient_id.strip() or not profile.recipient_type.strip()):
        raise OutboxValidationError("recipient_id and recipient_type are required")
    if not isinstance(profile.idempotent, bool) or not isinstance(profile.status_query_supported, bool):
        raise OutboxValidationError("recipient capability flags must be explicit booleans")
    if profile.idempotent and not (isinstance(profile.dedupe_key_field, str) and profile.dedupe_key_field.strip()):
        raise OutboxValidationError("idempotent recipients require an explicit dedupe key field")
    if (isinstance(profile.max_retries, bool) or not isinstance(profile.max_retries, int)
            or isinstance(profile.retry_horizon_seconds, bool) or not isinstance(profile.retry_horizon_seconds, int)
            or profile.max_retries < 0 or profile.retry_horizon_seconds <= 0):
        raise OutboxValidationError("recipient retry limits must be explicit and non-negative/positive")
    if (isinstance(profile.backoff_initial_seconds, bool) or not isinstance(profile.backoff_initial_seconds, int)
            or isinstance(profile.backoff_max_seconds, bool) or not isinstance(profile.backoff_max_seconds, int)
            or profile.backoff_initial_seconds <= 0 or profile.backoff_max_seconds < profile.backoff_initial_seconds):
        raise OutboxValidationError("recipient backoff limits are invalid")
    if not isinstance(profile.jitter_enabled, bool):
        raise OutboxValidationError("jitter_enabled must be an explicit boolean")


def delivery_dedupe_key(message: OutboxMessage, profile: RecipientProfile) -> str | None:
    validate_recipient_profile(profile)
    message = validate_outbox_message(message)
    return message.outbox_message_id if profile.idempotent else None


def delivery_decision(
    profile: RecipientProfile,
    *,
    failure_class: str | None = None,
    attempt_count: int = 0,
    confirmed_not_accepted: bool = False,
    duplicate_in_queue: bool = False,
) -> str:
    """Return an action, not an outbox status. Retries always retain message ID."""
    validate_recipient_profile(profile)
    if isinstance(attempt_count, bool) or not isinstance(attempt_count, int) or attempt_count < 0:
        raise OutboxValidationError("attempt_count must be non-negative")
    if duplicate_in_queue:
        return "SKIP_DUPLICATE"
    if failure_class is None:
        return "SEND"
    if not isinstance(failure_class, str) or failure_class not in FAILURE_CLASSES:
        raise OutboxValidationError("failure_class must be transient, permanent, or unknown")
    if failure_class == "permanent":
        return "FAIL_PERMANENT"
    if failure_class == "unknown":
        if profile.status_query_supported:
            return "QUERY_STATUS"
        if profile.idempotent and profile.dedupe_key_field and attempt_count < profile.max_retries:
            return "RETRY_SAME_ID"
        return "FAIL_MANUAL_REVIEW"
    if profile.idempotent and profile.dedupe_key_field and attempt_count < profile.max_retries:
        return "RETRY_SAME_ID"
    if confirmed_not_accepted and attempt_count < profile.max_retries:
        return "RETRY_SAME_ID"
    return "FAIL_MANUAL_REVIEW"


def validate_delivery_receipt(receipt: DeliveryReceipt) -> DeliveryReceipt:
    if not isinstance(receipt, DeliveryReceipt):
        raise OutboxValidationError("delivery receipt has an invalid type")
    require_outbox_message_id(receipt.outbox_message_id)
    if (not isinstance(receipt.recipient_id, str) or not receipt.recipient_id.strip()
            or isinstance(receipt.attempt_number, bool) or not isinstance(receipt.attempt_number, int)
            or receipt.attempt_number < 1):
        raise OutboxValidationError("receipt requires recipient_id and a positive attempt_number")
    if not isinstance(receipt.status, str) or receipt.status not in OUTBOX_STATUSES:
        raise OutboxValidationError("unsupported outbox status")
    attempted_at = parse_explicit_timestamp(receipt.attempted_at_utc, "attempted_at_utc")
    for field_name in ("error_code", "receipt_id", "dedupe_key", "duplicate_of_message_id", "proof_receipt_id"):
        value = getattr(receipt, field_name)
        if value is not None and (not isinstance(value, str) or not value.strip()):
            raise OutboxValidationError(f"{field_name} must be a non-empty string when supplied")
    if receipt.error_class is not None and (
        not isinstance(receipt.error_class, str) or receipt.error_class not in FAILURE_CLASSES
    ):
        raise OutboxValidationError("unsupported delivery error class")
    if not isinstance(receipt.delivery_unknown, bool) or not isinstance(receipt.manual_review, bool):
        raise OutboxValidationError("delivery_unknown and manual_review must be booleans")
    if receipt.status == "SENT":
        if not receipt.receipt_id or receipt.delivery_unknown or receipt.manual_review:
            raise OutboxValidationError("SENT requires a reliable receipt and a known delivery outcome")
    elif receipt.status == "FAILED":
        if receipt.error_class is None:
            raise OutboxValidationError("FAILED requires an error class")
        if receipt.error_class == "unknown" and not (receipt.delivery_unknown and receipt.manual_review):
            raise OutboxValidationError("unknown delivery requires delivery_unknown and manual_review")
    elif receipt.status == "SKIPPED_DUPLICATE":
        if not receipt.duplicate_of_message_id or not receipt.proof_receipt_id:
            raise OutboxValidationError("SKIPPED_DUPLICATE requires proof of the original delivery")
        require_outbox_message_id(receipt.duplicate_of_message_id)
        if receipt.duplicate_of_message_id == receipt.outbox_message_id:
            raise OutboxValidationError("a message cannot be a duplicate of itself")
    return DeliveryReceipt(
        **{**receipt.__dict__, "attempted_at_utc": attempted_at}
    )


def validate_receipt_context(
    receipt: DeliveryReceipt, *, expected_message_id: str, expected_recipient_id: str
) -> DeliveryReceipt:
    """Validate a receipt and bind it to the message/recipient being reconciled."""
    validated = validate_delivery_receipt(receipt)
    require_outbox_message_id(expected_message_id)
    if not isinstance(expected_recipient_id, str) or not expected_recipient_id.strip():
        raise OutboxValidationError("expected_recipient_id must be non-empty")
    if (validated.outbox_message_id != expected_message_id
            or validated.recipient_id != expected_recipient_id.strip()):
        raise OutboxValidationError("delivery receipt does not match expected message and recipient")
    return validated


def derive_outbox_status(receipts: list[DeliveryReceipt]) -> str | None:
    """Derive one of the three allowed statuses; no receipt means not yet attempted."""
    if not receipts:
        return None
    validated = [validate_delivery_receipt(receipt) for receipt in receipts]
    expected_message_id = validated[0].outbox_message_id
    expected_recipient_id = validated[0].recipient_id
    if any(
        item.outbox_message_id != expected_message_id
        or item.recipient_id != expected_recipient_id
        for item in validated[1:]
    ):
        raise OutboxValidationError("delivery receipts must belong to one message and recipient")
    if any(receipt.status == "SENT" for receipt in validated):
        return "SENT"
    if all(receipt.status == "SKIPPED_DUPLICATE" for receipt in validated):
        return "SKIPPED_DUPLICATE"
    if any(receipt.status == "FAILED" for receipt in validated):
        return "FAILED"
    return "SKIPPED_DUPLICATE"
