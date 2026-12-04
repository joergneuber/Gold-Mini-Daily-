"""Deterministic C1-C7 portfolio permission primitives.

This is a pure decision layer. It does not create orders, resize positions,
query a broker, persist account values, or infer instrument-specific risk.
Callers must supply exact decimal risk values and an authoritative equity
snapshot. A conflict is a permission result, never an instruction to close.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation, localcontext
import re
from typing import Iterable


class PortfolioRiskError(ValueError):
    """Raised when portfolio risk inputs are incomplete or inconsistent."""


def _decimal(value: object, field: str, *, positive: bool = False, nonnegative: bool = False) -> Decimal:
    if not isinstance(value, str) or not value.strip():
        raise PortfolioRiskError(f"{field} must be an exact decimal string")
    try:
        number = Decimal(value.strip())
    except InvalidOperation:
        raise PortfolioRiskError(f"{field} must be a valid decimal string") from None
    if not number.is_finite():
        raise PortfolioRiskError(f"{field} must be finite")
    if positive and number <= 0:
        raise PortfolioRiskError(f"{field} must be greater than zero")
    if nonnegative and number < 0:
        raise PortfolioRiskError(f"{field} must not be negative")
    return number


def _sum(values: Iterable[Decimal]) -> Decimal:
    items = list(values)
    if not items:
        return Decimal("0")
    precision = max(len(item.as_tuple().digits) + abs(item.as_tuple().exponent) for item in items)
    precision += len(str(len(items))) + 4
    with localcontext() as context:
        context.prec = max(context.prec, precision)
        result = Decimal("0")
        for item in items:
            result += item
        return result


def _fixed(value: Decimal) -> str:
    rendered = format(value, "f")
    if "." in rendered:
        rendered = rendered.rstrip("0").rstrip(".")
    return "0" if rendered in {"", "-0"} else rendered


@dataclass(frozen=True)
class RiskPosition:
    position_id: str
    strategy_id: str
    instrument_id: str
    direction: str
    initial_risk_r: str
    lifecycle: str


@dataclass(frozen=True)
class RiskCandidate:
    signal_id: str
    strategy_id: str
    instrument_id: str
    direction: str
    initial_risk_r: str


@dataclass(frozen=True)
class RiskDecision:
    signal_id: str
    status: str
    reason: str


@dataclass(frozen=True)
class RiskPeriod:
    period_key: str
    one_r_eur: str


@dataclass(frozen=True)
class DrawdownState:
    locked: bool = False
    qualifying_clean_cycles: int = 0
    last_drawdown_pct: str | None = None


def validate_risk_period(current: RiskPeriod | None, proposed: RiskPeriod) -> RiskPeriod:
    if current is not None and not isinstance(current, RiskPeriod):
        raise PortfolioRiskError("current risk period must be a RiskPeriod")
    if not isinstance(proposed, RiskPeriod) or not isinstance(proposed.period_key, str) or not proposed.period_key.strip():
        raise PortfolioRiskError("a non-empty calendar period key is required")
    period_key = proposed.period_key.strip()
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", period_key):
        raise PortfolioRiskError("period_key must be a calendar month in YYYY-MM format")
    value = _decimal(proposed.one_r_eur, "one_r_eur", positive=True)
    normalized = RiskPeriod(period_key, _fixed(value))
    if current is not None:
        if not isinstance(current.period_key, str) or not current.period_key.strip():
            raise PortfolioRiskError("current period key must be non-empty")
        if current.period_key.strip() == normalized.period_key:
            current_value = _decimal(current.one_r_eur, "current one_r_eur", positive=True)
            if current_value != value:
                raise PortfolioRiskError("1R euro value is immutable within its calendar period")
    return normalized


def risk_eur(risk_r: str, period: RiskPeriod) -> str:
    period = validate_risk_period(None, period)
    risk = _decimal(risk_r, "risk_r", nonnegative=True)
    one_r = _decimal(period.one_r_eur, "one_r_eur", positive=True)
    with localcontext() as context:
        context.prec = max(context.prec, len(risk.as_tuple().digits) + len(one_r.as_tuple().digits) + 8)
        return _fixed(risk * one_r)


def evaluate_signal_batch(
    positions: Iterable[RiskPosition],
    candidates: Iterable[RiskCandidate],
    *,
    portfolio_locked: bool = False,
    max_open_initial_risk_r: str = "2.0",
) -> tuple[RiskDecision, ...]:
    """Evaluate simultaneous candidates atomically, without priority or sizing."""
    if not isinstance(portfolio_locked, bool):
        raise PortfolioRiskError("portfolio_locked must be a boolean")
    open_positions = tuple(positions)
    new_signals = tuple(candidates)
    cap = _decimal(max_open_initial_risk_r, "max_open_initial_risk_r", positive=True)
    if any(not isinstance(item, RiskPosition) for item in open_positions):
        raise PortfolioRiskError("positions must contain RiskPosition records")
    if any(not isinstance(item, RiskCandidate) for item in new_signals):
        raise PortfolioRiskError("candidates must contain RiskCandidate records")
    if any(not isinstance(item.signal_id, str) or not item.signal_id.strip() for item in new_signals):
        raise PortfolioRiskError("candidate signal IDs must be non-empty strings")
    if len({item.signal_id for item in new_signals}) != len(new_signals):
        raise PortfolioRiskError("candidate signal IDs must be unique")
    if any(not isinstance(item.position_id, str) or not item.position_id.strip() for item in open_positions):
        raise PortfolioRiskError("position IDs must be non-empty strings")
    if len({item.position_id for item in open_positions}) != len(open_positions):
        raise PortfolioRiskError("position IDs must be unique")
    for item in open_positions:
        if not all(isinstance(value, str) and value.strip() for value in (
            item.position_id, item.strategy_id, item.instrument_id,
        )):
            raise PortfolioRiskError("position identity fields must be non-empty strings")
        if not isinstance(item.lifecycle, str) or item.lifecycle not in {"OPEN", "CLOSING", "CLOSED"}:
            raise PortfolioRiskError("position lifecycle is invalid")
        if not isinstance(item.direction, str) or item.direction not in {"LONG", "SHORT"}:
            raise PortfolioRiskError("position direction is invalid")
        if item.lifecycle != "CLOSED":
            _decimal(item.initial_risk_r, "position initial_risk_r", nonnegative=True)
    for item in new_signals:
        if not all(isinstance(value, str) and value.strip() for value in (
            item.signal_id, item.strategy_id, item.instrument_id,
        )):
            raise PortfolioRiskError("candidate identity fields must be non-empty strings")
        if item.direction not in {"LONG", "SHORT"}:
            raise PortfolioRiskError("candidate direction must be LONG or SHORT")
        _decimal(item.initial_risk_r, "candidate initial_risk_r", positive=True)

    if not new_signals:
        return ()

    reasons: dict[str, str] = {}
    if portfolio_locked:
        reasons.update((item.signal_id, "C7 drawdown lockout is active") for item in new_signals)

    active_positions = [item for item in open_positions if item.lifecycle != "CLOSED"]
    by_instrument: dict[str, set[str]] = {}
    for item in active_positions:
        by_instrument.setdefault(item.instrument_id, set()).add(item.direction)
    for item in new_signals:
        by_instrument.setdefault(item.instrument_id, set()).add(item.direction)
    conflicted_instruments = {
        instrument for instrument, directions in by_instrument.items() if len(directions) > 1
    }
    for item in new_signals:
        if item.instrument_id in conflicted_instruments:
            reasons[item.signal_id] = "C3 instrument-wide hedge blocker"

    current_risk = _sum(
        _decimal(item.initial_risk_r, "position initial_risk_r", nonnegative=True)
        for item in active_positions
    )
    candidate_risk = _sum(
        _decimal(item.initial_risk_r, "candidate initial_risk_r", positive=True)
        for item in new_signals if item.signal_id not in reasons
    )
    if _sum([current_risk, candidate_risk]) > cap:
        # Atomic batch semantics: no first-come/priority acceptance and no
        # implicit size-down. Every otherwise-eligible new signal conflicts.
        for item in new_signals:
            reasons.setdefault(item.signal_id, "C2/C5 shared 2.0R budget exceeded by atomic candidate batch")

    return tuple(
        RiskDecision(
            signal_id=item.signal_id,
            status="CONFLICT" if item.signal_id in reasons else "PERMITTED",
            reason=reasons.get(item.signal_id, "portfolio permission checks passed"),
        )
        for item in new_signals
    )


def update_drawdown_state(
    state: DrawdownState,
    *,
    peak_equity: str,
    current_equity: str,
    cycle_complete: bool,
    data_error: bool,
) -> DrawdownState:
    """Apply C7 10% lock / <=5% and two clean complete cycles to unlock."""
    if not isinstance(state, DrawdownState):
        raise PortfolioRiskError("state must be a DrawdownState")
    if not isinstance(state.locked, bool) or isinstance(state.qualifying_clean_cycles, bool) or not isinstance(state.qualifying_clean_cycles, int) or not 0 <= state.qualifying_clean_cycles <= 1:
        raise PortfolioRiskError("drawdown state counters or lock flag are invalid")
    peak = _decimal(peak_equity, "peak_equity", positive=True)
    current = _decimal(current_equity, "current_equity", positive=True)
    if not isinstance(cycle_complete, bool) or not isinstance(data_error, bool):
        raise PortfolioRiskError("cycle_complete and data_error must be booleans")
    if current > peak:
        raise PortfolioRiskError("peak_equity must be the authoritative high-water mark and cannot be below current_equity")
    with localcontext() as context:
        context.prec = max(context.prec, len(peak.as_tuple().digits) + len(current.as_tuple().digits) + 12)
        drawdown = (peak - current) / peak * Decimal("100")
    drawdown_text = _fixed(drawdown)
    if drawdown >= Decimal("10"):
        return DrawdownState(locked=True, qualifying_clean_cycles=0, last_drawdown_pct=drawdown_text)
    if not state.locked:
        return DrawdownState(locked=False, qualifying_clean_cycles=0, last_drawdown_pct=drawdown_text)
    if drawdown > Decimal("5"):
        return DrawdownState(locked=True, qualifying_clean_cycles=0, last_drawdown_pct=drawdown_text)
    if data_error:
        return DrawdownState(locked=True, qualifying_clean_cycles=0, last_drawdown_pct=drawdown_text)
    if not cycle_complete:
        return replace(state, last_drawdown_pct=drawdown_text)
    clean_cycles = state.qualifying_clean_cycles + 1
    if clean_cycles >= 2:
        return DrawdownState(locked=False, qualifying_clean_cycles=0, last_drawdown_pct=drawdown_text)
    return DrawdownState(locked=True, qualifying_clean_cycles=clean_cycles, last_drawdown_pct=drawdown_text)
