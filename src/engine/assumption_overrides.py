"""
Valuer-controlled assumption overrides.

A valuer may replace the calibrated revenue growth, EBITDA margin, discount
rate or terminal growth, but only with a written reason. Every override is
logged with the calibrated value it replaced, so the report and the audit
trail show what was changed, by how much, and why.
"""
from __future__ import annotations

import dataclasses
import json
import re
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

MIN_REASON_CHARS = 15
MAX_REASON_CHARS = 600
MAX_OVERRIDES = 4
# Terminal growth must stay this far below the discount rate (Gordon growth).
MIN_WACC_GROWTH_GAP = 0.005


@dataclass(frozen=True)
class FieldSpec:
    label: str
    min_pct: float
    max_pct: float


FIELDS: dict[str, FieldSpec] = {
    "revenue_growth": FieldSpec("Revenue growth (per year)", -30.0, 60.0),
    "ebitda_margin": FieldSpec("EBITDA margin", -20.0, 80.0),
    "discount_rate": FieldSpec("Discount rate (WACC)", 4.0, 35.0),
    "terminal_growth": FieldSpec("Terminal growth", -2.0, 8.0),
}

_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class AssumptionError(ValueError):
    """Raised when an override is missing a reason or is out of range."""


@dataclass(frozen=True)
class AssumptionOverride:
    field: str
    value: float  # decimal, e.g. 0.125 for 12.5%
    reason: str

    @property
    def label(self) -> str:
        return FIELDS[self.field].label


@dataclass(frozen=True)
class AppliedOverride:
    field: str
    label: str
    calibrated_pct: float | None  # None when the accounts give no value to compare with
    override_pct: float
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


def _clean_reason(raw: Any) -> str:
    text = _CONTROL_CHARS.sub("", str(raw or "")).strip()
    if len(text) < MIN_REASON_CHARS:
        raise AssumptionError(f"Give a reason of at least {MIN_REASON_CHARS} characters for each changed assumption.")
    if len(text) > MAX_REASON_CHARS:
        raise AssumptionError(f"Keep each reason under {MAX_REASON_CHARS} characters.")
    return text


def _parse_one(item: Any) -> AssumptionOverride:
    if not isinstance(item, Mapping):
        raise AssumptionError("Each assumption must be an object with field, value_pct and reason.")
    field = str(item.get("field") or "")
    spec = FIELDS.get(field)
    if spec is None:
        raise AssumptionError(f"Unknown assumption '{field}'. Allowed: {', '.join(FIELDS)}.")
    try:
        value_pct = float(item.get("value_pct"))
    except (TypeError, ValueError):
        raise AssumptionError(f"{spec.label}: value must be a number in percent.") from None
    if value_pct != value_pct or not spec.min_pct <= value_pct <= spec.max_pct:
        raise AssumptionError(f"{spec.label} must be between {spec.min_pct:g}% and {spec.max_pct:g}%.")
    return AssumptionOverride(field=field, value=value_pct / 100.0, reason=_clean_reason(item.get("reason")))


def parse_overrides(raw: Any) -> tuple[AssumptionOverride, ...]:
    """Validate overrides from a JSON string or list. Empty input means none."""
    if raw is None or raw == "" or raw == []:
        return ()
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            raise AssumptionError("Assumptions must be valid JSON.") from None
    if not isinstance(raw, list):
        raise AssumptionError("Assumptions must be a list.")
    if len(raw) > MAX_OVERRIDES:
        raise AssumptionError(f"At most {MAX_OVERRIDES} assumptions can be changed.")
    overrides = tuple(_parse_one(item) for item in raw)
    fields = [o.field for o in overrides]
    if len(set(fields)) != len(fields):
        raise AssumptionError("Each assumption can be changed only once.")
    by_field = {o.field: o.value for o in overrides}
    wacc, growth = by_field.get("discount_rate"), by_field.get("terminal_growth")
    if wacc is not None and growth is not None and growth > wacc - MIN_WACC_GROWTH_GAP:
        raise AssumptionError("Terminal growth must be at least 0.5% below the discount rate.")
    return overrides


def to_payload(overrides: Iterable[AssumptionOverride]) -> list[dict[str, Any]]:
    """Serialisable form for task queues: value back in percent."""
    return [{"field": o.field, "value_pct": round(o.value * 100.0, 6), "reason": o.reason} for o in overrides]


def _pct(value: float) -> float:
    return round(float(value) * 100.0, 4)


def apply_driver_overrides(drivers: Any, overrides: Iterable[AssumptionOverride], margin_measured: bool = True) -> tuple[Any, list[AppliedOverride]]:
    """Return a copy of the calibrated drivers with growth and margin overrides."""
    by_field = {o.field: o for o in overrides}
    changes: dict[str, float] = {}
    log: list[AppliedOverride] = []
    growth = by_field.get("revenue_growth")
    if growth is not None:
        changes.update(revenue_cagr=growth.value, revenue_growth=growth.value)
        log.append(AppliedOverride(growth.field, growth.label, _pct(drivers.revenue_growth), _pct(growth.value), growth.reason))
    margin = by_field.get("ebitda_margin")
    if margin is not None:
        changes["avg_ebitda_margin"] = margin.value
        log.append(AppliedOverride(margin.field, margin.label, _pct(drivers.avg_ebitda_margin) if margin_measured else None, _pct(margin.value), margin.reason))
    return (dataclasses.replace(drivers, **changes) if changes else drivers), log


def resolve_rates(
    calibrated_wacc: float,
    calibrated_growth: float,
    overrides: Iterable[AssumptionOverride],
) -> tuple[float, float, list[AppliedOverride]]:
    """Return the (wacc, terminal growth) to use and the log of any overrides."""
    by_field = {o.field: o for o in overrides}
    wacc, growth, log = calibrated_wacc, calibrated_growth, []
    rate = by_field.get("discount_rate")
    if rate is not None:
        wacc = rate.value
        log.append(AppliedOverride(rate.field, rate.label, _pct(calibrated_wacc), _pct(rate.value), rate.reason))
    tg = by_field.get("terminal_growth")
    if tg is not None:
        growth = tg.value
        log.append(AppliedOverride(tg.field, tg.label, _pct(calibrated_growth), _pct(tg.value), tg.reason))
    if growth > wacc - MIN_WACC_GROWTH_GAP:
        raise AssumptionError(
            f"Terminal growth {growth:.2%} must be at least 0.5% below the discount rate {wacc:.2%}."
        )
    return wacc, growth, log
