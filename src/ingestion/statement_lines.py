"""Rows of a company's annual statements from Yahoo Finance, by year-end."""
from __future__ import annotations

import math
from typing import Any, Dict, Optional, Sequence, Tuple

import pandas as pd

WORKED_OUT_SALES = (
    "Total sales were not given by the source, so they are operating profit plus operating costs, "
    "which can leave out other income"
)


def reported_line(frame: Any, *names: str) -> Dict[pd.Timestamp, float]:
    """Values by year-end for the first of `names` that has any."""
    for name in names:
        if frame is None or frame.empty or name not in frame.index:
            continue
        row = pd.to_numeric(frame.loc[name], errors="coerce")
        found = {pd.Timestamp(day).normalize(): float(v) for day, v in row.items() if pd.notna(v) and math.isfinite(v)}
        if found:
            return found
    return {}


def is_financial_company(income: Any, balance: Any, years: Sequence[pd.Timestamp]) -> bool:
    """Whether the accounts are laid out as a bank's, lender's or insurer's.

    Those report no operating profit, cost of sales or current assets, because borrowing and
    customers' money are part of the business. The industry label cannot tell: Visa and American
    Express share one.
    """
    ordinary = (
        reported_line(income, "Operating Income"),
        reported_line(income, "Cost Of Revenue"),
        reported_line(balance, "Current Assets"),
    )
    return not any(year in line for line in ordinary for year in years)


def total_sales(income: Any, years: Sequence[pd.Timestamp]) -> Tuple[Dict[pd.Timestamp, float], Optional[str]]:
    """Total sales by year-end, and a note if they had to be worked out.

    "Operating Revenue" is no substitute: it can be sales before rebates or excise duty, more than
    twice the total, or leave out whole lines of business. All `years` use one measure, because a
    change between two of them would look like growth.
    """
    given = reported_line(income, "Total Revenue")
    if all(year in given for year in years):
        return given, None
    profit, costs = reported_line(income, "Operating Income"), reported_line(income, "Total Expenses")
    worked_out = {year: profit[year] + costs[year] for year in profit if year in costs}
    if all(year in worked_out for year in years):
        return worked_out, WORKED_OUT_SALES
    return given, None
