"""
Market-implied cross-check (reverse DCF).

Given the projected free cash flows of a solved DCF and today's share price,
solve for the discount rate and the terminal growth rate the market price
implies, using exactly the same discounting and Gordon terminal value as
``run_dcf_valuation``. A valuer can then say "the price assumes X% growth
forever" instead of only "our value is 50% below the market".
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, List, Optional

from financial_engine.valuation.terminal import NO_WORKING_CAPITAL, EndingWorkingCapital

BISECTION_STEPS = 200
RATE_GAP = 0.0005          # keep WACC strictly above terminal growth
MAX_RATE = 0.60
MIN_GROWTH = -0.10
WITHIN_RANGE_PCT = 15.0    # |gap| up to this is "in line with the market"


@dataclass(frozen=True)
class MarketImpliedCheck:
    market_price: float
    model_value: float
    gap_pct: float
    implied_wacc: Optional[float]
    implied_terminal_growth: Optional[float]
    model_wacc: float
    model_terminal_growth: float
    exit_multiple_value: Optional[float]
    exit_multiple: Optional[float]
    verdict: str

    def to_dict(self) -> dict:
        def pct(v: Optional[float]) -> Optional[float]:
            return None if v is None else round(v * 100.0, 2)

        return {
            "market_price": round(self.market_price, 2),
            "model_value": round(self.model_value, 2),
            "gap_pct": round(self.gap_pct, 2),
            "implied_wacc_pct": pct(self.implied_wacc),
            "implied_terminal_growth_pct": pct(self.implied_terminal_growth),
            "model_wacc_pct": pct(self.model_wacc),
            "model_terminal_growth_pct": pct(self.model_terminal_growth),
            "exit_multiple_value": None if self.exit_multiple_value is None else round(self.exit_multiple_value, 2),
            "exit_multiple": self.exit_multiple,
            "verdict": self.verdict,
        }


def price_per_share(
    fcff: List[float], wacc: float, growth: float, debt: float, cash: float, shares: float,
    ending: EndingWorkingCapital = NO_WORKING_CAPITAL,
) -> float:
    """Value per share with the engine's DCF formula (end-year discounting, Gordon TV)."""
    factors = [1.0 / ((1.0 + wacc) ** (t + 1)) for t in range(len(fcff))]
    pv = sum(f * d for f, d in zip(fcff, factors))
    terminal = ending.next_year_cash(fcff[-1], growth) / (wacc - growth)
    return (pv + terminal * factors[-1] - debt + cash) / shares


def _bisect(fn: Callable[[float], float], lo: float, hi: float) -> Optional[float]:
    """Root of a monotonic fn on [lo, hi]; None when the root is not bracketed."""
    f_lo, f_hi = fn(lo), fn(hi)
    if f_lo * f_hi > 0:
        return None
    for _ in range(BISECTION_STEPS):
        mid = (lo + hi) / 2.0
        f_mid = fn(mid)
        if f_lo * f_mid <= 0:
            hi = mid
        else:
            lo, f_lo = mid, f_mid
    return (lo + hi) / 2.0


def implied_wacc(
    price: float, fcff: List[float], growth: float, debt: float, cash: float, shares: float,
    ending: EndingWorkingCapital = NO_WORKING_CAPITAL,
) -> Optional[float]:
    return _bisect(
        lambda w: price_per_share(fcff, w, growth, debt, cash, shares, ending) - price,
        growth + RATE_GAP,
        MAX_RATE,
    )


def implied_terminal_growth(
    price: float, fcff: List[float], wacc: float, debt: float, cash: float, shares: float,
    ending: EndingWorkingCapital = NO_WORKING_CAPITAL,
) -> Optional[float]:
    return _bisect(
        lambda g: price_per_share(fcff, wacc, g, debt, cash, shares, ending) - price,
        MIN_GROWTH,
        wacc - RATE_GAP,
    )


def _verdict(gap_pct: float, implied_g: Optional[float], implied_w: Optional[float], model_g: float, model_w: float) -> str:
    if abs(gap_pct) <= WITHIN_RANGE_PCT:
        return "In line with the market: the model value is within 15% of the share price."
    direction = "above" if gap_pct > 0 else "below"
    parts = [f"The model value is {abs(gap_pct):.0f}% {direction} the share price."]
    if implied_g is not None:
        parts.append(
            f"To justify the price at a {model_w:.2%} discount rate, cash flows would have to grow "
            f"{implied_g:.2%} a year forever (the model assumes {model_g:.2%})."
        )
    if implied_w is not None:
        parts.append(f"Equivalently, the price implies a {implied_w:.2%} discount rate.")
    parts.append("Review the growth and discount-rate assumptions before relying on the value.")
    return " ".join(parts)


def market_implied_check(
    dcf_result, market_price: float, exit_multiple: Optional[float] = None
) -> Optional[MarketImpliedCheck]:
    """Build the cross-check from a solved DCFResult. None when there is no usable price."""
    shares = float(getattr(dcf_result, "shares_outstanding", 0.0) or 0.0)
    fcff = [float(x) for x in (getattr(dcf_result, "fcff", None) or [])]
    if market_price <= 0 or shares <= 0 or not fcff:
        return None
    wacc = float(dcf_result.wacc)
    growth = float(dcf_result.terminal_growth_rate)
    debt = float(dcf_result.base_debt)
    cash = float(dcf_result.base_cash)
    model_value = float(dcf_result.value_per_share)
    gap_pct = (model_value / market_price - 1.0) * 100.0
    ending = getattr(dcf_result, "ending_working_capital", NO_WORKING_CAPITAL)
    imp_w = implied_wacc(market_price, fcff, growth, debt, cash, shares, ending)
    imp_g = implied_terminal_growth(market_price, fcff, wacc, debt, cash, shares, ending)
    exit_value = getattr(dcf_result, "value_per_share_exit_multiple", None)
    exit_mult = exit_multiple
    return MarketImpliedCheck(
        market_price=market_price,
        model_value=model_value,
        gap_pct=gap_pct,
        implied_wacc=imp_w,
        implied_terminal_growth=imp_g,
        model_wacc=wacc,
        model_terminal_growth=growth,
        exit_multiple_value=None if exit_value is None else float(exit_value),
        exit_multiple=exit_mult,
        verdict=_verdict(gap_pct, imp_g, imp_w, growth, wacc),
    )
