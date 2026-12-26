"""
drivers.py — DriverCalibrator: calibrates historical financial drivers
and generates Base/Bull/Bear scenario assumptions.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Dict, List, Optional, Sequence, Tuple

from financial_engine.schedules.fixed_assets import yearly_wear
from src.engine.history import gross_profit, last_reported, numbers, years_with_balances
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
GROWTH_STEP = 0.03  # how far the Bull and Bear cases are from the Base case, up and down
MARGIN_STEP = 0.02
SPENDING_STEP = 0.01
LOSSES_NOTE = ("The company makes losses, and faster growth would only make them larger. The Bull and Bear cases therefore use the same sales growth "
               "as the Base case and differ in margins and capital spending.")


def _ratios(top: list, bottom: list, positive_only: bool = False) -> List[float]:
    """top/bottom for the years that report both; a missing figure is skipped, never read as zero."""
    return [t / b for t, b in zip(top, bottom)
            if t is not None and b is not None and (b > 0 if positive_only else b != 0)]


def _mean(values: List[float], default: float) -> float:
    return sum(values) / len(values) if values else default


def _share(part: Sequence[Optional[float]], whole: Sequence[Optional[float]], default: float, years: int = 0) -> float:
    """What the part is of the whole over the last years that report both, or over all of them, added together.

    A plain average of the yearly shares would let a first year with hardly any sales decide the forecast.
    """
    both = [(p, w) for p, w in zip(part, whole) if p is not None and w][-years:]
    total = sum(w for _, w in both)
    return sum(p for p, _ in both) / total if total else default


def _interest_rate(interest: Sequence[Optional[float]], debt: Sequence[Optional[float]]) -> Optional[float]:
    """Interest over the average of the debt at the start and at the end of its year, all years together.

    The debt at the start of the first year is not known. If no other year can be measured, the debt at the end of the year is used.
    """
    during = [None, *((start + end) / 2 if start is not None and end is not None else None for start, end in zip(debt, debt[1:]))]
    for owed in (during, debt):
        both = [(paid, amount) for paid, amount in zip(interest, owed) if paid is not None and amount is not None and amount > 0]
        if both:
            return sum(paid for paid, _ in both) / sum(amount for _, amount in both)
    return None


def _depreciation(charged: Sequence[Optional[float]], assets: Sequence[Optional[float]], sales: Sequence[Optional[float]]) -> Tuple[float, float, List[str]]:
    """The rate by the rule for listed companies, the share of sales those assets cannot explain, and what a reader should know about both."""
    if last_reported(assets) is None:
        cost = _share(charged, sales, 0.0, MARGIN_YEARS)
        note = (f"The accounts list no fixed assets. The depreciation they charge, {cost:.1%} of sales, is therefore taken off the measured "
                "operating margin, as what it costs each year to replace what wears out.")
        return DEFAULT_DEPRECIATION_RATE, cost, [note] if cost else []
    measured, unexplained = yearly_wear(charged, assets, sales)
    notes = []
    if measured is None and any(assets):
        notes.append(f"No depreciation rate can be measured from the accounts: {_percent(DEFAULT_DEPRECIATION_RATE)} is assumed.")
    if unexplained:
        notes.append(f"The fixed assets in the accounts do not explain all depreciation. The rest, {unexplained:.1%} of sales, "
                     "is taken off the measured operating margin.")
    return DEFAULT_DEPRECIATION_RATE if measured is None else measured, unexplained, notes


def _percent(value: float) -> str:
    return f"{value * 100:g}%"


def _sales_growth(sales: Sequence[Optional[float]]) -> Tuple[float, List[str]]:
    """Growth a year for the forecast, and what a reader should know about it.

    It is measured from the first year with sales: a new company has none before, and some files fill a year they lack with zeros.
    One year of very fast growth, as when a start-up makes its first sales, must not be repeated for five years.
    """
    first, last = next((year for year, amount in enumerate(sales) if amount and amount > 0), None), last_reported(sales)
    if first is None or last <= first or sales[last] <= 0:
        return DEFAULT_GROWTH, [f"Revenue growth cannot be measured from the accounts: {_percent(DEFAULT_GROWTH)} a year is assumed."]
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
        rev, cogs, assets = line["revenue"], line["cogs"], line["net_fixed_assets"]
        has_balances = years_with_balances(hist, width)
        debt = [owed if known else None for owed, known in zip(line["debt"], has_balances)]
        last = last_reported(rev)
        revenue_cagr, notes = _sales_growth(rev)

        # --- Margins (last three years together) ---
        avg_gross_margin = _share(gross_profit(line), rev, 0.40, MARGIN_YEARS)
        # Whoever runs the model refuses accounts without operating profit, unless a valuer gave the margin.
        avg_ebitda_margin = _share(line["ebitda"], rev, 0.18, MARGIN_YEARS)

        # --- Working capital days: a balance the accounts do not show is nil ---
        dso_days = DAYS * _share(line["receivables"], rev, 0.0)
        dii_days = DAYS * _share(line["inventory"], cogs, 0.0)
        dpo_days = DAYS * _share(line["payables"], cogs, 0.0)

        # --- Effective tax rate ---
        # A tax credit does not show what rate the company pays.
        tax_rates = [rate for rate in _ratios(line["tax"], line["pbt"], positive_only=True) if rate >= 0][-MARGIN_YEARS:]
        effective_tax_rate = _mean(tax_rates, DEFAULT_TAX_RATE)
        if not tax_rates:
            notes.append(f"No tax rate can be measured from the accounts: {_percent(DEFAULT_TAX_RATE)} is assumed.")

        # --- Interest rate ---
        interest_rate = _interest_rate(line["interest"], debt)
        if interest_rate is None:
            interest_rate = DEFAULT_INTEREST_RATE
            if any(debt):
                notes.append(f"No interest rate can be measured from the accounts: {_percent(DEFAULT_INTEREST_RATE)} is assumed.")

        # --- Debt repayment (average annual reduction) ---
        debt_repayment_annual = _mean(
            [max(a - b, 0.0) for a, b in zip(debt, debt[1:]) if a is not None and b is not None], 0.0)

        # --- Depreciation ---
        owned = [amount if known else None for amount, known in zip(assets, has_balances)]
        dep_rate, unexplained, wear_notes = _depreciation(line["depreciation"], owned, rev)
        avg_ebitda_margin -= unexplained
        notes.extend(wear_notes)

        # --- Capital spending ---
        latest_assets = last_reported(assets)
        if _ratios(line["capex"], rev):
            capex_intensity = _share([None if spent is None else abs(spent) for spent in line["capex"]], rev, 0.0)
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
        The Base case, a Bull case with faster growth, better margins and less capital spending, and a Bear case with the reverse.
        At a loss on every sale slower growth would be good news, so the cases of a loss-making company keep the same growth.
        """
        makes_losses = drivers.avg_ebitda_margin < 0
        base = replace(drivers, notes=(*drivers.notes, LOSSES_NOTE)) if makes_losses else drivers
        step = 0.0 if makes_losses else GROWTH_STEP
        slower = min(base.revenue_growth, max(base.revenue_growth - step, -0.50))
        bull = replace(
            base, revenue_cagr=base.revenue_cagr + step, revenue_growth=base.revenue_growth + step,
            avg_gross_margin=min(base.avg_gross_margin + MARGIN_STEP, 0.99), avg_ebitda_margin=min(base.avg_ebitda_margin + MARGIN_STEP, 0.99),
            capex_intensity=max(base.capex_intensity - SPENDING_STEP, 0.0))
        bear = replace(
            base, revenue_cagr=slower, revenue_growth=slower,
            avg_gross_margin=base.avg_gross_margin - MARGIN_STEP, avg_ebitda_margin=base.avg_ebitda_margin - MARGIN_STEP,
            capex_intensity=base.capex_intensity + SPENDING_STEP)
        return {"Base": base, "Bull": bull, "Bear": bear}
