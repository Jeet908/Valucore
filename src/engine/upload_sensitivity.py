"""
upload_sensitivity.py - Revalues an upload at other discount and growth rates.

Everything here uses the formula the issued value came from, so the centre of the table and
of the simulation is the issued value.
"""
from __future__ import annotations

from dataclasses import asdict
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from financial_engine.valuation.terminal import YearAfterForecast, smallest_gap

WACC_STEPS = (-0.02, -0.01, 0.0, 0.01, 0.02)
GROWTH_STEPS = (-0.01, -0.005, 0.0, 0.005, 0.01)
TITLE = "Value per share"

# The results page describes the simulation with these figures.
RUNS = 10_000
SEED = 42
WACC_SPREAD, GROWTH_SPREAD, CASH_FLOW_SPREAD = 0.0075, 0.005, 0.08
WACC_LIMITS, CASH_FLOW_LIMITS = (0.03, 0.30), (0.5, 1.8)
MIN_GAP = 0.005
BINS = 15


def value_per_share(
    flows: Sequence[float], wacc: float, growth: float, net_debt: float, shares: float,
    year_after: Optional[YearAfterForecast] = None,
) -> Optional[float]:
    """Discounted cash flows plus a growing perpetuity, less net debt; None when growth reaches the rate."""
    if not flows or not shares or wacc <= growth:
        return None
    present = sum(flow / (1.0 + wacc) ** (year + 1) for year, flow in enumerate(flows))
    terminal = (year_after or YearAfterForecast.growing(flows[-1])).cash(growth) / (wacc - growth) / (1.0 + wacc) ** len(flows)
    return (present + terminal - net_debt) / shares


def sensitivity_table(
    flows: Sequence[float], wacc: float, growth: float, net_debt: float, shares: float,
    year_after: Optional[YearAfterForecast] = None,
) -> Dict[str, Any]:
    """Value per share at five discount rates (rows) and five growth rates (columns); None where they are too close."""
    rates: List[float] = [wacc + step for step in WACC_STEPS]
    growths: List[float] = [growth + step for step in GROWTH_STEPS]
    gap = smallest_gap(wacc, growth)
    return {
        "title": TITLE,
        "row_values": rates,
        "col_values": growths,
        "matrix": [[None if r - g < gap else value_per_share(flows, r, g, net_debt, shares, year_after)
                    for g in growths] for r in rates],
    }


def simulate(
    flows: Sequence[float], wacc: float, growth: float, net_debt: float, shares: float,
    market_price: Optional[float] = None, year_after: Optional[YearAfterForecast] = None,
) -> Optional[Dict[str, Any]]:
    """Value per share across random discount rates, growth rates and cash flows; None without cash flows."""
    if not flows or not shares:
        return None
    rng = np.random.default_rng(SEED)
    rates = np.clip(rng.normal(wacc, WACC_SPREAD, RUNS), *WACC_LIMITS)
    growths = np.minimum(rng.normal(growth, GROWTH_SPREAD, RUNS), rates - MIN_GAP)
    scale = np.clip(rng.normal(1.0, CASH_FLOW_SPREAD, RUNS), *CASH_FLOW_LIMITS)

    cash = np.asarray(flows, dtype=float)
    discount = (1.0 + rates[:, None]) ** -np.arange(1, len(cash) + 1)
    terminal = (year_after or YearAfterForecast.growing(cash[-1])).cash(growths) / (rates - growths) * discount[:, -1]
    prices = ((discount @ cash + terminal) * scale - net_debt) / shares

    counts, edges = np.histogram(prices, bins=BINS)
    p5, median, p95 = (round(float(p), 2) for p in np.percentile(prices, (5, 50, 95)))
    return {
        "iterations": RUNS,
        "mean_price": round(float(prices.mean()), 2),
        "median_price": median,
        "std_dev": round(float(prices.std()), 2),
        "min_price": round(float(prices.min()), 2),
        "max_price": round(float(prices.max()), 2),
        "p5_var": p5,
        "pct_5": p5,
        "pct_95": p95,
        # Without a market price there is nothing to be undervalued against.
        "prob_undervalued": round(float((prices > market_price).mean() * 100.0), 1) if market_price else None,
        "histogram_bins": [round(float(edge), 2) for edge in edges],
        "histogram_counts": [int(count) for count in counts],
    }


def page_figures(
    scenario: Mapping[str, Any], market_price: Optional[float],
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    """The table and simulation the results page shows for one scenario; empty when no model was run."""
    dcf = scenario.get("dcf_results")
    if not dcf:
        return {}, None
    flows, wacc, growth = list(scenario["ufcf"]), scenario["wacc"], dcf["terminal_growth_rate"]
    net_debt, shares, year_after = dcf["net_debt"], dcf["shares"], scenario["year_after_forecast"]
    table = {
        # Full precision: the page revalues from these, and its centre must match the headline.
        "center_wacc": wacc,
        "center_growth": growth,
        "fcff_list": flows,
        "year_after_forecast": asdict(year_after),
        "base_debt": max(0.0, net_debt),
        "base_cash": max(0.0, -net_debt),
        "shares_outstanding": shares,
        "current_market_price": market_price,
        "row_values": dcf["sensitivity_row_values"],
        "col_values": dcf["sensitivity_col_values"],
        "matrix": [[None if v is None else round(v, 2) for v in row] for row in dcf["sensitivity_matrix"]],
    }
    return table, simulate(flows, wacc, growth, net_debt, shares, market_price, year_after)
