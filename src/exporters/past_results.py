"""
What a report says about a company's past years.

Every sentence states figures from the company's own accounts. What they do not show is said to be missing or left out.
"""
from __future__ import annotations

from typing import List, Mapping, Optional, Sequence

Line = Mapping[str, Optional[float]]

NO_CASH_FLOW = "No cash flow statement is given for past years."
MODELLED_PAST = ("The firm publishes its revenue only. Costs, profit and balances shown for past years are modelled from it, "
                 "not reported.")


def _known(years: Sequence[str], *lines: Line) -> List[str]:
    return [year for year in years if all(line.get(year) is not None for line in lines)]


def _over(years: Sequence[str]) -> str:
    return f"in {years[0]}" if len(years) == 1 else f"over {years[0]} to {years[-1]}"


def _money(amount: float, currency: str) -> str:
    return f"{currency} ({-amount:,.1f})" if round(amount, 1) < 0 else f"{currency} {abs(amount):,.1f}"


def _margin(name: str, years: Sequence[str], revenue: Line, profit: Line) -> str:
    """The margin in the first and the last year that has both figures, or nothing without one."""
    shown = [year for year in _known(years, revenue, profit) if revenue[year] > 0]
    if not shown:
        return ""
    first, last = (round(100.0 * profit[year] / revenue[year], 1) for year in (shown[0], shown[-1]))
    if len(shown) == 1:
        return f"{name} was {last:.1f}% in {shown[-1]}."
    change = round(last - first, 1)
    moved = f"{'up' if change > 0 else 'down'} {abs(change):.1f} points" if change else "unchanged"
    return f"{name} was {first:.1f}% in {shown[0]} and {last:.1f}% in {shown[-1]}, {moved}."


def margin_text(years: Sequence[str], revenue: Line, gross_profit: Line, ebitda: Line) -> str:
    """How gross and EBITDA margins moved over the reported years."""
    if not any((revenue.get(year) or 0.0) > 0 for year in years):
        return "No sales are given for past years."
    margins = (_margin(name, years, revenue, line) for name, line in (("Gross margin", gross_profit), ("EBITDA margin", ebitda)))
    return " ".join(filter(None, margins)) or "No profit figures are given for past years."


def _cash_sentence(years: Sequence[str], cfo: Line, net_income: Line, currency: str) -> str:
    cash, profit = (sum(line[year] for year in years) for line in (cfo, net_income))
    earned = f"Cash from operations was {_money(cash, currency)} {_over(years)}"
    if cash > 0 and profit > 0:
        return f"{earned}, {cash / profit:.0%} of net income."
    return f"{earned}, and net income was {_money(profit, currency)}."


def cash_text(years: Sequence[str], cfo: Line, net_income: Line, capex: Line, revenue: Line, currency: str) -> str:
    """How much of the profit arrived as cash over the reported years, and how much was spent on assets."""
    paid, spent = _known(years, cfo, net_income), _known(years, capex, revenue)
    cash = _cash_sentence(paid, cfo, net_income, currency) if paid else NO_CASH_FLOW
    if not spent:
        return f"{cash} Capital spending is not given{'' if paid else ' either'}."
    spending, sales = (sum(line[year] for year in spent) for line in (capex, revenue))
    when = "" if spent == paid else f" {_over(spent)}"
    share = f", {spending / sales:.1%} of sales" if sales > 0 else ""
    return f"{cash} Capital spending was {_money(spending, currency)}{when}{share}."
