"""Validated gold-underlying observations and fail-closed monetary input gates.

Provider-neutral: no network access, feed choice, commodity unit, lot size,
multiplier, tick size, precision, warrant value, or EUR conversion is inferred.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, localcontext
import re
from typing import Any


class GoldReferenceError(ValueError):
    """Raised when a gold reference or monetary risk input is unsafe."""


def _required_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise GoldReferenceError(f"{field} must be a non-empty string")
    return value.strip()


def _decimal(value: Any, field: str, *, positive: bool = False) -> Decimal:
    if not isinstance(value, str) or not value.strip():
        raise GoldReferenceError(f"{field} must be supplied as an exact decimal string")
    try:
        number = Decimal(value.strip())
    except InvalidOperation:
        raise GoldReferenceError(f"{field} must be a valid decimal string") from None
    if not number.is_finite():
        raise GoldReferenceError(f"{field} must be finite")
    if positive and number <= 0:
        raise GoldReferenceError(f"{field} must be greater than zero")
    return number


def _fixed(value: Decimal) -> str:
    rendered = format(value, "f")
    if "." in rendered:
        rendered = rendered.rstrip("0").rstrip(".")
    return "0" if rendered in {"", "-0"} else rendered


def _timestamp(value: Any, field: str) -> datetime:
    raw = _required_text(value, field)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})", raw):
        raise GoldReferenceError(f"{field} must be RFC-3339 with an explicit timezone")
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        raise GoldReferenceError(f"{field} is not a valid timestamp") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise GoldReferenceError(f"{field} must include an explicit timezone")
    return parsed.astimezone(timezone.utc)


def _timestamp_text(value: datetime) -> str:
    return value.isoformat(timespec="microseconds").replace("+00:00", "Z")


@dataclass(frozen=True)
class GoldPriceObservation:
    provider: str
    feed_id: str
    instrument_id: str
    price: str
    currency: str
    price_basis: str
    source_timestamp: str
    ingestion_timestamp: str


@dataclass(frozen=True)
class GoldPriceValidation:
    status: str
    provider: str
    feed_id: str
    instrument_id: str
    price: str
    currency: str
    price_basis: str
    source_timestamp_utc: str
    ingestion_timestamp_utc: str
    age_seconds: int
    decision_eligible: bool
    reason: str


def validate_gold_price_observation(
    observation: GoldPriceObservation,
    *,
    now_utc: str,
    max_age_seconds: int,
) -> GoldPriceValidation:
    """Stale data is retained as metadata but never decision-eligible."""
    if not isinstance(observation, GoldPriceObservation):
        raise GoldReferenceError("observation must be a GoldPriceObservation")
    if isinstance(max_age_seconds, bool) or not isinstance(max_age_seconds, int) or max_age_seconds <= 0:
        raise GoldReferenceError("max_age_seconds must be an explicitly configured positive integer")
    provider = _required_text(observation.provider, "provider")
    feed_id = _required_text(observation.feed_id, "feed_id")
    instrument_id = _required_text(observation.instrument_id, "instrument_id")
    currency = _required_text(observation.currency, "currency")
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise GoldReferenceError("currency must be an explicit three-letter uppercase code")
    price_basis = _required_text(observation.price_basis, "price_basis")
    price = _decimal(observation.price, "price", positive=True)
    source_time = _timestamp(observation.source_timestamp, "source_timestamp")
    ingest_time = _timestamp(observation.ingestion_timestamp, "ingestion_timestamp")
    now = _timestamp(now_utc, "now_utc")
    if ingest_time < source_time:
        raise GoldReferenceError("ingestion_timestamp must not precede source_timestamp")
    if source_time > now or ingest_time > now:
        raise GoldReferenceError("future source or ingestion timestamp is not eligible")
    age_delta = now - source_time
    age = age_delta.days * 86400 + age_delta.seconds
    fresh = age_delta <= timedelta(seconds=max_age_seconds)
    return GoldPriceValidation(
        status="FRESH" if fresh else "STALE",
        provider=provider,
        feed_id=feed_id,
        instrument_id=instrument_id,
        price=_fixed(price),
        currency=currency,
        price_basis=price_basis,
        source_timestamp_utc=_timestamp_text(source_time),
        ingestion_timestamp_utc=_timestamp_text(ingest_time),
        age_seconds=age,
        decision_eligible=fresh,
        reason="within configured freshness limit" if fresh else "source observation exceeds configured freshness limit",
    )


@dataclass(frozen=True)
class ManualGoldEntryReference:
    reference_id: str
    instrument_id: str
    price: str
    currency: str
    price_basis: str
    captured_at: str


def validate_manual_gold_entry(reference: ManualGoldEntryReference) -> ManualGoldEntryReference:
    """Validate a manual gold reference without inventing its unit."""
    if not isinstance(reference, ManualGoldEntryReference):
        raise GoldReferenceError("reference must be a ManualGoldEntryReference")
    normalized = ManualGoldEntryReference(
        reference_id=_required_text(reference.reference_id, "reference_id"),
        instrument_id=_required_text(reference.instrument_id, "instrument_id"),
        price=_fixed(_decimal(reference.price, "price", positive=True)),
        currency=_required_text(reference.currency, "currency"),
        price_basis=_required_text(reference.price_basis, "price_basis"),
        captured_at=_timestamp_text(_timestamp(reference.captured_at, "captured_at")),
    )
    if not re.fullmatch(r"[A-Z]{3}", normalized.currency):
        raise GoldReferenceError("currency must be an explicit three-letter uppercase code")
    return normalized


@dataclass(frozen=True)
class MonetaryRiskSnapshot:
    """Manually supplied EUR account snapshot; never derived from gold points."""

    period_key: str
    one_r_eur: str
    initial_equity_eur: str
    realized_pnl_eur: str
    unrealized_pnl_eur: str
    prior_high_water_mark_eur: str
    as_of_timestamp: str
    source: str = "MANUAL_USER"


@dataclass(frozen=True)
class MonetaryRiskAssessment:
    status: str
    period_key: str
    one_r_eur: str
    equity_eur: str
    high_water_mark_eur: str
    drawdown_pct: str
    as_of_timestamp_utc: str
    reason: str


def validate_monetary_risk_snapshot(
    snapshot: MonetaryRiskSnapshot,
    *,
    now_utc: str,
    max_age_seconds: int,
) -> MonetaryRiskAssessment:
    """Validate complete Model-A inputs; incomplete/stale values fail closed."""
    if not isinstance(snapshot, MonetaryRiskSnapshot):
        raise GoldReferenceError("snapshot must be a MonetaryRiskSnapshot")
    if isinstance(max_age_seconds, bool) or not isinstance(max_age_seconds, int) or max_age_seconds <= 0:
        raise GoldReferenceError("max_age_seconds must be an explicitly configured positive integer")
    period = _required_text(snapshot.period_key, "period_key")
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", period):
        raise GoldReferenceError("period_key must use YYYY-MM")
    if _required_text(snapshot.source, "source") != "MANUAL_USER":
        raise GoldReferenceError("monetary snapshot source must be MANUAL_USER until another source is explicitly approved")
    one_r = _decimal(snapshot.one_r_eur, "one_r_eur", positive=True)
    initial = _decimal(snapshot.initial_equity_eur, "initial_equity_eur", positive=True)
    realized = _decimal(snapshot.realized_pnl_eur, "realized_pnl_eur")
    unrealized = _decimal(snapshot.unrealized_pnl_eur, "unrealized_pnl_eur")
    prior_hwm = _decimal(snapshot.prior_high_water_mark_eur, "prior_high_water_mark_eur", positive=True)
    as_of = _timestamp(snapshot.as_of_timestamp, "as_of_timestamp")
    now = _timestamp(now_utc, "now_utc")
    if as_of > now:
        raise GoldReferenceError("monetary snapshot timestamp is in the future")
    if now - as_of > timedelta(seconds=max_age_seconds):
        raise GoldReferenceError("monetary snapshot is stale; monetary permissions remain blocked")
    with localcontext() as context:
        context.prec = max(
            context.prec,
            *(len(value.as_tuple().digits) + abs(value.as_tuple().exponent) for value in (one_r, initial, realized, unrealized, prior_hwm)),
            16,
        )
        equity = initial + realized + unrealized
        if not equity.is_finite() or equity <= 0:
            raise GoldReferenceError("computed account equity must be finite and greater than zero")
        high_water = max(prior_hwm, equity)
        drawdown = (high_water - equity) / high_water * Decimal("100")
    return MonetaryRiskAssessment(
        status="READY",
        period_key=period,
        one_r_eur=_fixed(one_r),
        equity_eur=_fixed(equity),
        high_water_mark_eur=_fixed(high_water),
        drawdown_pct=_fixed(drawdown),
        as_of_timestamp_utc=_timestamp_text(as_of),
        reason="complete, exact, fresh manual EUR inputs validated",
    )
