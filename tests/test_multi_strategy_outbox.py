from __future__ import annotations

import pytest

from multi_strategy.outbox import (
    DeliveryReceipt,
    OutboxValidationError,
    RecipientProfile,
    build_outbox_message,
    compare_outbox_messages,
    delivery_dedupe_key,
    delivery_decision,
    derive_outbox_status,
    outbox_message_id,
    validate_receipt_context,
    validate_delivery_receipt,
    validate_outbox_message,
    validate_recipient_profile,
)


def profile(*, idempotent=True, status_query=False, dedupe="Idempotency-Key", max_retries=3):
    return RecipientProfile(
        recipient_id="primary-notification-v1",
        recipient_type="WEBHOOK" if idempotent else "SMTP",
        idempotent=idempotent,
        status_query_supported=status_query,
        dedupe_key_field=dedupe,
        max_retries=max_retries,
        retry_horizon_seconds=3600,
        backoff_initial_seconds=30,
        backoff_max_seconds=600,
        jitter_enabled=True,
    )


def receipt(status, **kwargs):
    values = {
        "outbox_message_id": "obx_" + "a" * 64,
        "recipient_id": "primary-notification-v1",
        "attempt_number": 1,
        "attempted_at_utc": "2026-12-03T11:00:00Z",
        "status": status,
    }
    values.update(kwargs)
    return DeliveryReceipt(**values)


def test_outbox_message_id_is_deterministic_and_recipient_scoped():
    first = outbox_message_id("TP1", "event-1", "recipient-a")
    assert first == outbox_message_id("TP1", "event-1", "recipient-a")
    assert first != outbox_message_id("TP1", "event-1", "recipient-b")
    assert first != outbox_message_id("TP2", "event-1", "recipient-a")
    assert first.startswith("obx_")


def test_message_payload_is_redacted_before_hashing_and_time_is_normalized():
    message = build_outbox_message(
        alert_type="TP1",
        event_id="event-1",
        recipient_id="recipient-a",
        payload={"gold_level": "4200.50", "api_key": "private"},
        created_at_utc="2026-12-03T12:00:00+01:00",
    )
    assert message.payload["api_key"] == "[REDACTED]"
    assert message.payload_sha256
    assert message.created_at_utc == "2026-12-03T11:00:00.000000Z"


def test_recipient_profile_requires_explicit_capabilities_and_retry_policy():
    validate_recipient_profile(profile())
    with pytest.raises(OutboxValidationError):
        validate_recipient_profile(profile(idempotent=True, dedupe=None))
    with pytest.raises(OutboxValidationError):
        validate_recipient_profile(profile(max_retries=-1))


def test_delivery_decisions_preserve_same_id_and_fail_safe_for_smtp_unknown():
    webhook = profile()
    smtp = profile(idempotent=False, status_query=False, dedupe=None)
    assert delivery_decision(webhook) == "SEND"
    assert delivery_decision(webhook, failure_class="transient", attempt_count=1) == "RETRY_SAME_ID"
    assert delivery_decision(webhook, failure_class="unknown", attempt_count=1) == "RETRY_SAME_ID"
    assert delivery_decision(webhook, failure_class="permanent") == "FAIL_PERMANENT"
    assert delivery_decision(smtp, failure_class="unknown") == "FAIL_MANUAL_REVIEW"
    assert delivery_decision(smtp, failure_class="transient", confirmed_not_accepted=True) == "RETRY_SAME_ID"
    assert delivery_decision(smtp, failure_class="transient") == "FAIL_MANUAL_REVIEW"
    assert delivery_decision(smtp, duplicate_in_queue=True) == "SKIP_DUPLICATE"


def test_delivery_decision_rejects_unhashable_failure_class():
    with pytest.raises(OutboxValidationError, match="failure_class must be transient"):
        delivery_decision(profile(), failure_class=["unknown"])


def test_status_query_is_preferred_when_recipient_supports_it():
    query_profile = profile(idempotent=False, status_query=True, dedupe=None)
    assert delivery_decision(query_profile, failure_class="unknown") == "QUERY_STATUS"


def test_retry_exhaustion_does_not_create_an_unbounded_retry_loop():
    assert delivery_decision(profile(max_retries=2), failure_class="transient", attempt_count=2) == "FAIL_MANUAL_REVIEW"


def test_sent_requires_reliable_recipient_receipt():
    good = validate_delivery_receipt(receipt("SENT", receipt_id="provider-receipt-1"))
    assert good.status == "SENT"
    with pytest.raises(OutboxValidationError):
        validate_delivery_receipt(receipt("SENT"))


def test_receipt_rejects_unhashable_error_class_without_leaking_type_error():
    with pytest.raises(OutboxValidationError, match="unsupported delivery error class"):
        validate_delivery_receipt(receipt("FAILED", error_class=["unknown"]))


def test_unknown_smtp_delivery_is_failed_and_requires_manual_review():
    unknown = validate_delivery_receipt(
        receipt("FAILED", error_class="unknown", delivery_unknown=True, manual_review=True)
    )
    assert unknown.status == "FAILED"
    with pytest.raises(OutboxValidationError):
        validate_delivery_receipt(receipt("FAILED", error_class="unknown"))


def test_skipped_duplicate_requires_proof_of_original_delivery():
    good = validate_delivery_receipt(
        receipt("SKIPPED_DUPLICATE", duplicate_of_message_id="obx_" + "b" * 64, proof_receipt_id="receipt-1")
    )
    assert good.status == "SKIPPED_DUPLICATE"
    with pytest.raises(OutboxValidationError):
        validate_delivery_receipt(receipt("SKIPPED_DUPLICATE"))


def test_receipt_optional_identifiers_are_strict_strings():
    with pytest.raises(OutboxValidationError):
        validate_delivery_receipt(receipt("SENT", receipt_id=123))
    with pytest.raises(OutboxValidationError):
        validate_delivery_receipt(receipt(
            "SKIPPED_DUPLICATE", duplicate_of_message_id="not-an-outbox-id",
            proof_receipt_id="receipt-1",
        ))


def test_duplicate_receipt_cannot_reference_its_own_message():
    own_id = "obx_" + "a" * 64
    with pytest.raises(OutboxValidationError):
        validate_delivery_receipt(receipt(
            "SKIPPED_DUPLICATE", duplicate_of_message_id=own_id, proof_receipt_id="receipt-1",
        ))


def test_receipt_context_binds_message_and_recipient():
    current = receipt("SENT", receipt_id="provider-receipt-1")
    assert validate_receipt_context(
        current, expected_message_id=current.outbox_message_id,
        expected_recipient_id=current.recipient_id,
    ).status == "SENT"
    with pytest.raises(OutboxValidationError):
        validate_receipt_context(
            current, expected_message_id="obx_" + "b" * 64,
            expected_recipient_id=current.recipient_id,
        )
    with pytest.raises(OutboxValidationError):
        validate_receipt_context(
            current, expected_message_id=current.outbox_message_id,
            expected_recipient_id="another-recipient",
        )


def test_outbox_status_rejects_receipts_from_different_messages_or_recipients():
    sent = receipt("SENT", receipt_id="provider-receipt-1")
    other_message = receipt(
        "FAILED", error_class="permanent", outbox_message_id="obx_" + "b" * 64,
    )
    other_recipient = receipt(
        "FAILED", error_class="permanent", recipient_id="another-recipient",
    )
    with pytest.raises(OutboxValidationError, match="one message and recipient"):
        derive_outbox_status([sent, other_message])
    with pytest.raises(OutboxValidationError, match="one message and recipient"):
        derive_outbox_status([sent, other_recipient])


def test_outbox_status_is_derived_only_from_allowed_receipts():
    assert derive_outbox_status([]) is None
    assert derive_outbox_status([receipt("FAILED", error_class="permanent")]) == "FAILED"
    assert derive_outbox_status([receipt("SKIPPED_DUPLICATE", duplicate_of_message_id="obx_" + "b" * 64, proof_receipt_id="receipt-1")]) == "SKIPPED_DUPLICATE"
    assert derive_outbox_status([
        receipt("FAILED", error_class="unknown", delivery_unknown=True, manual_review=True),
        receipt("SENT", receipt_id="provider-receipt-1"),
    ]) == "SENT"
    with pytest.raises(OutboxValidationError):
        derive_outbox_status([receipt("DATA_ERROR")])


def test_outbox_payload_conflict_is_not_silently_treated_as_duplicate():
    first = build_outbox_message(
        alert_type="TP1", event_id="event-1", recipient_id="recipient-a",
        payload={"gold_level": "4200.50"}, created_at_utc="2026-12-03T11:00:00Z",
    )
    same = build_outbox_message(
        alert_type="TP1", event_id="event-1", recipient_id="recipient-a",
        payload={"gold_level": "4200.50"}, created_at_utc="2026-12-03T11:01:00Z",
    )
    changed = build_outbox_message(
        alert_type="TP1", event_id="event-1", recipient_id="recipient-a",
        payload={"gold_level": "4201.00"}, created_at_utc="2026-12-03T11:00:00Z",
    )
    assert compare_outbox_messages(first, same) == "EXISTS_SAME"
    with pytest.raises(OutboxValidationError):
        compare_outbox_messages(first, changed)
    assert validate_outbox_message(first).outbox_message_id == first.outbox_message_id


def test_idempotent_recipient_uses_stable_outbox_message_id_as_dedupe_key():
    message = build_outbox_message(
        alert_type="ENTRY", event_id="event-1", recipient_id="recipient-a",
        payload={"entry": "4200.50"}, created_at_utc="2026-12-03T11:00:00Z",
    )
    assert delivery_dedupe_key(message, profile()) == message.outbox_message_id
    assert delivery_dedupe_key(message, profile(idempotent=False, dedupe=None)) is None
