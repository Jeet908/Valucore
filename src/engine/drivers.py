"""
drivers.py — DriverCalibrator: calibrates historical financial drivers
and generates Base/Bull/Bear scenario assumptions.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from src.engine.history import gross_profit, last_reported, numbers
from src.ingestion.sales_forecast import MAX_START


@dataclass
class ProjectedDrivers:
    revenue_cagr: float = 0.10
    avg_gross_margin: float = 0.40
    avg_ebitda_margin: float = 0.18
    dso_days: float = 45.0
    dii_days: float = 50.0
    dpo_days: float = 60.0
    effective_tax_rate: float = 0.25
    capex_intensity: float = 0.05
    interest_rate: float = 0.09
    debt_repayment_annual: float = 30.0
    depreciation_rate: float = 0.10
    dividend_payout: float = 0.25
    # optional per-year growth override (populated in scenario copies)
    revenue_growth: float = 0.10
    # What could not be measured from the accounts, and what was used instead
    notes: tuple = ()


DEFAULT_GROWTH = 0.10
DEFAULT_TAX_RATE = 0.25
DEFAULT_INTEREST_RATE = 0.09
DEFAULT_DEPRECIATION_RATE = 0.10
DAYS = 365
MARGIN_YEARS = 3


def _ratios(top: list, bottom: list, positive_only: bool = False) -> List[float]:
    """top/bottom for the years that report both; a missing figure is skipped, never read as zero."""
    return [t / b for t, b in zip(top, bottom)
            if t is not None and b is not None and (b > 0 if positive_only else b != 0)]


def _mean(values: List[float], default: float) -> float:
    return sum(values) / len(values) if values else default


def _percent(value: float) -> str:
    return f"{value * 100:g}%"


def _sales_growth(sales: Sequence[Optional[float]]) -> Tuple[float, List[str]]:
    """Growth a year for the forecast, and what a reader should know about it.

    One year of very fast growth, as when a start-up makes its first sales, must not be repeated for five years.
    """
    first, last = next((year for year, amount in enumerate(sales) if amount is not None), None), last_reported(sales)
    if first is None or last <= first or sales[first] <= 0 or sales[last] <= 0:
        return DEFAULT_GROWTH, [f"Revenue growth cannot be measured from one year of accounts: {_percent(DEFAULT_GROWTH)} a year is assumed."]
    measured = (sales[last] / sales[first]) ** (1.0 / (last - first)) - 1.0
    if round(measured, 3) <= MAX_START:
        return measured, []
    return MAX_START, [f"Sales grew {measured:,.1%} a year in the accounts. Unless the valuer sets another rate, the forecast uses {_percent(MAX_START)} a year: "
                       "few companies grow faster for five years. This limit is our assumption, not a published figure."]


class DriverCalibrator:
    """Calibrates projection drivers from a historical financials dict."""

    def calibrate(self, hist: dict) -> ProjectedDrivers:
        """
        hist keys (all lists, most-recent last):
          revenue, cogs, gross_profit, ebitda, depreciation, interest, tax, pat,
          receivables, inventory, payables, net_fixed_assets, debt, capex
        Returns a ProjectedDrivers object.
        """
        width = len(hist.get("revenue") or [])
        line = {key: numbers(hist.get(key), width) for key in (
            "revenue", "cogs", "gross_profit", "ebitda", "depreciation", "interest", "tax", "pbt",
            "receivables", "inventory", "payables", "capex", "debt", "net_fixed_assets")}
        rev, cogs, debt, assets = line["revenue"], line["cogs"], line["debt"], line["net_fixed_assets"]
        last = last_reported(rev)
        revenue_cagr, notes = _sales_growth(rev)

        # --- Margins (3-year average) ---
        avg_gross_margin = _mean(_ratios(gross_profit(line), rev)[-MARGIN_YEARS:], 0.40)
        # Whoever runs the model refuses accounts without operating profit, unless a valuer gave the margin.
        avg_ebitda_margin = _mean(_ratios(line["ebitda"], rev)[-MARGIN_YEARS:], 0.18)

        # --- Working capital days: a balance the accounts do not show is nil ---
        dso_days = DAYS * _mean(_ratios(line["receivables"], rev), 0.0)
        dii_days = DAYS * _mean(_ratios(line["inventory"], cogs), 0.0)
        dpo_days = DAYS * _mean(_ratios(line["payables"], cogs), 0.0)

        # --- Effective tax rate ---
        # A tax credit does not show what rate the company pays.
        tax_rates = [rate for rate in _ratios(line["tax"], line["pbt"], positive_only=True) if rate >= 0][-MARGIN_YEARS:]
        effective_tax_rate = _mean(tax_rates, DEFAULT_TAX_RATE)
        if not tax_rates:
            notes.append(f"No tax rate can be measured from the accounts: {_percent(DEFAULT_TAX_RATE)} is assumed.")

        # --- Interest rate (interest / average debt) ---
        if width >= 2:
            average_debt = [(a + b) / 2 if a is not None and b is not None else None for a, b in zip(debt, debt[1:])]
            interest_rates = _ratios(line["interest"][:-1], average_debt, positive_only=True)
        else:
            interest_rates = _ratios(line["interest"], debt, positive_only=True)
        interest_rate = _mean(interest_rates, DEFAULT_INTEREST_RATE)
        if not interest_rates and any(debt):
            notes.append(f"No interest rate can be measured from the accounts: {_percent(DEFAULT_INTEREST_RATE)} is assumed.")

        # --- Debt repayment (average annual reduction) ---
        debt_repayment_annual = _mean(
            [max(a - b, 0.0) for a, b in zip(debt, debt[1:]) if a is not None and b is not None], 0.0)

        # --- Depreciation rate on opening net fixed assets ---
        dep_rates = _ratios(line["depreciation"][1:], assets[:-1], positive_only=True)
        dep_rate = _mean(dep_rates, DEFAULT_DEPRECIATION_RATE)
        if not dep_rates and any(assets):
            notes.append(f"No depreciation rate can be measured from the accounts: {_percent(DEFAULT_DEPRECIATION_RATE)} is assumed.")

        # --- Capital spending ---
        capex_ratios = [abs(ratio) for ratio in _ratios(line["capex"], rev)]
        latest_assets = last_reported(assets)
        if capex_ratios:
            capex_intensity = _mean(capex_ratios, 0.0)
        elif latest_assets is not None and assets[latest_assets] > 0 and last is not None and rev[last] > 0:
            capex_intensity = dep_rate * assets[latest_assets] / rev[last]
            notes.append("Capital spending cannot be measured from the accounts: enough to replace each year's depreciation is assumed.")
        else:
            capex_intensity = 0.0

        return ProjectedDrivers(
            revenue_cagr=revenue_cagr,
            avg_gross_margin=avg_gross_margin,
            avg_ebitda_margin=avg_ebitda_margin,
            dso_days=dso_days,
            dii_days=dii_days,
            dpo_days=dpo_days,
            effective_tax_rate=effective_tax_rate,
            capex_intensity=capex_intensity,
            interest_rate=interest_rate,
            debt_repayment_annual=debt_repayment_annual,
            depreciation_rate=dep_rate,
            revenue_growth=revenue_cagr,
            notes=tuple(notes),
        )

    def generate_scenarios(self, drivers: ProjectedDrivers) -> Dict[str, ProjectedDrivers]:
        """
        Returns Base, Bull, and Bear scenario ProjectedDrivers objects.
        Bull: revenue_growth +3%, margins +2%, capex -1%
        Bear: revenue_growth -3%, margins -2%, capex +1%
        """
        import copy

        base = copy.deepcopy(drivers)

        bull = copy.deepcopy(drivers)
        bull.revenue_cagr = drivers.revenue_cagr + 0.03
        bull.revenue_growth = bull.revenue_cagr
        bull.avg_gross_margin = min(drivers.avg_gross_margin + 0.02, 0.99)
        bull.avg_ebitda_margin = min(drivers.avg_ebitda_margin + 0.02, 0.99)
        bull.capex_intensity = max(drivers.capex_intensity - 0.01, 0.0)

        bear = copy.deepcopy(drivers)
        bear.revenue_cagr = max(drivers.revenue_cagr - 0.03, -0.50)
        bear.revenue_growth = bear.revenue_cagr
        bear.avg_gross_margin = max(drivers.avg_gross_margin - 0.02, 0.0)
        bear.avg_ebitda_margin = max(drivers.avg_ebitda_margin - 0.02, 0.0)
        bear.capex_intensity = drivers.capex_intensity + 0.01

        return {"Base": base, "Bull": bull, "Bear": bear}
