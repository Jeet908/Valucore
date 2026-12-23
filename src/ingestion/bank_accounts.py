"""Reported annual accounts for a listed bank, from Yahoo Finance.

Banks report no revenue, inventory or operating debt in the ordinary sense, so only the lines a
bank valuation needs are read: income, tax, profit and equity belonging to ordinary shareholders,
and dividends. Nothing is estimated: without at least three complete years the bank is refused.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import pandas as pd

from src.ingestion.statement_lines import reported_line

MIN_YEARS = 3
MAX_YEARS = 5


class BankAccountsUnavailable(ValueError):
    """The bank's reported accounts are missing or incomplete."""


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
    total_income = reported_line(income, "Total Revenue")
    revenue = total_income or reported_line(income, "Operating Revenue")  # printed, but not part of the value
    tax = reported_line(income, "Tax Provision")
    profit = reported_line(income, "Net Income Common Stockholders")
    equity = reported_line(balance, "Common Stock Equity")
    days = _latest_unbroken([d for d in equity if d in revenue and d in tax and d in profit and revenue[d] > 0])
    if len(days) < MIN_YEARS:
        raise BankAccountsUnavailable(f"only {len(days)} complete years of bank accounts are reported")

    paid = reported_line(stock.cashflow, "Common Stock Dividend Paid", "Cash Dividends Paid")
    dividends_reported = all(d in paid for d in days)
    assets = reported_line(balance, "Total Assets")
    tangible = reported_line(balance, "Tangible Book Value")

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
        "total_income_reported": bool(total_income),
        "total_assets": latest(assets),
        "tangible_equity": latest(tangible),
    }
