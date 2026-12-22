"""Reported annual accounts for a listed bank, from Yahoo Finance.

Banks report no revenue, inventory or operating debt in the ordinary sense, so only the lines a
bank valuation needs are read: income, tax, profit and equity belonging to ordinary shareholders,
and dividends. Nothing is estimated: without at least three complete years the bank is refused.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional

import pandas as pd

MIN_YEARS = 3
MAX_YEARS = 5


class BankAccountsUnavailable(ValueError):
    """The bank's reported accounts are missing or incomplete."""


def _line(frame: Any, *names: str) -> Dict[pd.Timestamp, float]:
    """Values by year-end for the first of `names` that has any."""
    for name in names:
        if frame is None or frame.empty or name not in frame.index:
            continue
        row = pd.to_numeric(frame.loc[name], errors="coerce")
        found = {pd.Timestamp(day).normalize(): float(v) for day, v in row.items() if pd.notna(v) and math.isfinite(v)}
        if found:
            return found
    return {}


def _latest_unbroken(days: List[pd.Timestamp]) -> List[pd.Timestamp]:
    """The most recent run of year-ends about a year apart."""
    run: List[pd.Timestamp] = []
    for day in sorted(days, reverse=True):
        if run and not 350 <= (run[-1] - day).days <= 380:
            break
        run.append(day)
    return sorted(run[:MAX_YEARS])


def read_bank_accounts(stock: Any, scale: float) -> Dict[str, Any]:
    """Accounts in units of `scale`, oldest year first; raises BankAccountsUnavailable if incomplete."""
    income, balance = stock.income_stmt, stock.balance_sheet
    revenue = _line(income, "Total Revenue", "Operating Revenue")
    tax = _line(income, "Tax Provision")
    profit = _line(income, "Net Income Common Stockholders")
    equity = _line(balance, "Common Stock Equity")
    days = _latest_unbroken([d for d in equity if d in revenue and d in tax and d in profit and revenue[d] > 0])
    if len(days) < MIN_YEARS:
        raise BankAccountsUnavailable(f"only {len(days)} complete years of bank accounts are reported")

    paid = _line(stock.cashflow, "Common Stock Dividend Paid", "Cash Dividends Paid")
    dividends_reported = all(d in paid for d in days)
    assets = _line(balance, "Total Assets")
    tangible = _line(balance, "Tangible Book Value")

    def column(line: Dict[pd.Timestamp, float]) -> List[float]:
        return [round(line[d] / scale, 6) for d in days]

    def latest(line: Dict[pd.Timestamp, float]) -> Optional[float]:
        return round(line[days[-1]] / scale, 6) if days[-1] in line else None

    return {
        "years": [f"FY{d.year % 100:02d}A" for d in days],
        "year_end": days[-1].date().isoformat(),
        "revenue": column(revenue),
        "tax": column(tax),
        "profit": column(profit),
        "equity": column(equity),
        "dividends": [abs(v) for v in column(paid)] if dividends_reported else [0.0] * len(days),
        "dividends_reported": dividends_reported,
        "total_assets": latest(assets),
        "tangible_equity": latest(tangible),
    }
