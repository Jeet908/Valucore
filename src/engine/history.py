"""
history.py - Completes a reported history from its own lines.

Files rarely print EBITDA, and a missing line must never be read as zero. Operating profit
is worked out from the lines the accounts do report, and each step is noted. When those
lines are not enough, it stays missing and the caller decides.
"""
from __future__ import annotations

from math import isclose
from typing import Any, Dict, List, Mapping, Optional, Sequence

Series = List[Optional[float]]

_OWNED = ("cash", "receivables", "inventory", "net_fixed_assets", "other_assets")
_OWED = ("payables", "debt", "other_liabilities", "total_liab_equity")
_BALANCES = (*_OWNED, "total_assets", *_OWED, "share_capital", "retained_earnings", "total_equity")
_ROUNDING = 0.01  # the share by which rounded lines may miss their total


class AccountsIncomplete(ValueError):
    """The accounts lack something without which no value can be given."""

    code = "accounts_incomplete"
    details: Mapping[str, Any] = {}  # what the page needs to ask for it, where it can


class OperatingProfitNotFound(AccountsIncomplete):
    """No operating profit is reported, and the reported lines are not enough to work it out."""

    code = "no_operating_profit"


class BalanceSheetNotFound(AccountsIncomplete):
    """The accounts show what the company earns, but not what it owns and owes."""

    code = "no_balance_sheet"


class UnitNotStated(AccountsIncomplete):
    """Neither the file nor the person running the model says what unit the amounts are in."""

    code = "unit_not_stated"

    def __init__(self, message: str, currency: str, currency_named: bool, latest_sales: float) -> None:
        super().__init__(message)
        self.details = {"unit_question": {"currency": currency, "currency_named": currency_named,
                                          "latest_sales": latest_sales}}


def numbers(values: Any, width: int) -> Series:
    """The series as floats or None, `width` long."""
    out: Series = []
    for value in list(values or [])[:width]:
        try:
            out.append(None if value is None else float(value))
        except (TypeError, ValueError):
            out.append(None)
    return out + [None] * (width - len(out))


def last_reported(values: Sequence[Optional[float]]) -> Optional[int]:
    """The position of the latest reported figure, or None."""
    return next((i for i in reversed(range(len(values))) if values[i] is not None), None)


def _all_or_none(*values: Optional[float]) -> Optional[float]:
    return None if any(v is None for v in values) else sum(values)  # type: ignore[arg-type]


def _nil_without(charge: Optional[float], balance: Optional[float]) -> Optional[float]:
    """A missing charge is nil only when there is no balance that would cause one."""
    return 0.0 if charge is None and not balance else charge


def _operating_costs(hist: Dict[str, Any], width: int) -> Series:
    """Costs between gross profit and EBITDA, or None for years where they are not all given."""
    if hist.get("operating_costs"):
        return numbers(hist["operating_costs"], width)
    staff = numbers(hist.get("employee_costs"), width)
    other = numbers(hist.get("other_expenses") or hist.get("other_opex"), width)
    return [_all_or_none(s, o) for s, o in zip(staff, other)]


def gross_profit(line: Dict[str, Series]) -> Series:
    """Revenue less cost of sales where it is not printed. Accounts without that line have no such cost."""
    given = last_reported(line["cogs"]) is not None
    costs = line["cogs"] if given else [0.0] * len(line["cogs"])
    return [g if g is not None else _all_or_none(r, -c if c is not None else None)
            for g, r, c in zip(line["gross_profit"], line["revenue"], costs)]


def _net_profit(hist: Dict[str, Any], pbt: Series, tax: Series) -> Series:
    """Profit after tax as reported under any of its names, or profit before tax less tax."""
    reported = next((hist[name] for name in ("pat", "net_income", "reported_net_income") if hist.get(name)), None)
    return [p if p is not None else _all_or_none(before, -t if t is not None else None)
            for p, before, t in zip(numbers(reported, len(pbt)), pbt, tax)]


def complete_history(hist: Dict[str, Any]) -> Dict[str, Any]:
    """A copy with profit at every level and capital spending worked out where missing."""
    width = len(hist.get("revenue") or [])
    line = {key: numbers(hist.get(key), width) for key in (
        "revenue", "cogs", "gross_profit", "ebitda", "ebit", "depreciation", "interest", "pbt", "tax", "pat",
        "other_income", "net_fixed_assets", "debt", "capex")}
    charged = {charge: [_nil_without(c, b) for c, b in zip(line[charge], line[balance])]
               for charge, balance in (("depreciation", "net_fixed_assets"), ("interest", "debt"))}
    costs = _operating_costs(hist, width)
    used: List[str] = []

    def worked_out(value: Optional[float], how: str) -> Optional[float]:
        if value is not None and how not in used:
            used.append(how)
        return value

    ebitda: Series = []
    for i in range(width):
        depreciation, interest = charged["depreciation"][i], charged["interest"][i]
        other_income = -(line["other_income"][i] or 0.0)
        value = line["ebitda"][i]
        if value is None:
            value = worked_out(_all_or_none(line["ebit"][i], depreciation), "EBIT plus depreciation")
        if value is None:
            value = worked_out(_all_or_none(line["pbt"][i], interest, depreciation, other_income),
                               "profit before tax plus interest and depreciation, less other income")
        if value is None:
            value = worked_out(_all_or_none(line["pat"][i], line["tax"][i], interest, depreciation, other_income),
                               "profit after tax plus tax, interest and depreciation, less other income")
        if value is None and line["revenue"][i] is not None and costs[i] is not None:
            value = worked_out(line["revenue"][i] - (line["cogs"][i] or 0.0) - costs[i],
                               "revenue less the cost lines in the file, which must therefore list every cost")
        ebitda.append(value)

    ebit = [e if e is not None else _all_or_none(p, -d if d is not None else None)
            for e, p, d in zip(line["ebit"], ebitda, charged["depreciation"])]
    pbt = [t if t is not None else _all_or_none(e, -n if n is not None else None)
           for t, e, n in zip(line["pbt"], ebit, charged["interest"])]
    capex, capex_worked_out = _capital_spending(line, years_with_balances(hist, width))

    notes = list(hist.get("history_notes") or [])
    if used:
        notes.append(f"EBITDA is not reported, so it was worked out as {'; or '.join(used)}.")
    if capex_worked_out:
        notes.append("Capital spending is not reported, so it was worked out as the change in fixed assets plus depreciation.")
    return {**hist, "gross_profit": gross_profit(line), "ebitda": ebitda, "ebit": ebit, "pbt": pbt,
            "pat": _net_profit(hist, pbt, line["tax"]), "capex": capex, "history_notes": notes}


def years_with_balances(hist: Dict[str, Any], width: int) -> List[bool]:
    """Whether each year has a balance sheet. Some files fill a year they lack with zeros, which say nothing about what the company owned."""
    lines = [numbers(hist.get(name), width) for name in _BALANCES]
    return [any(line[year] for line in lines) for year in range(width)]


def _shows_what_is_owed(year: Mapping[str, Optional[float]]) -> bool:
    """Whether a year's lines show what the company owns and what it owes. It owes nothing if the owners' money pays for all it owns."""
    owned = sum(year[name] or 0.0 for name in _OWNED)
    if not owned:
        return False
    owners = year["total_equity"] or (year["share_capital"] or 0.0) + (year["retained_earnings"] or 0.0)
    return any(year[name] is not None for name in _OWED) or isclose(owned, owners, rel_tol=_ROUNDING)


def require_balance_sheet(hist: Dict[str, Any]) -> None:
    """Refuse accounts without a balance sheet. The debt, equipment and new spending would count as nil, and the value would be far too high.

    One in any year is enough. Closing stock, share capital or the cash of a cash flow statement can stand beside a profit and loss
    account, so none of them shows that there is one.
    """
    width = len(hist.get("revenue") or [])
    line = {name: numbers(hist.get(name), width) for name in _BALANCES}
    if any(_shows_what_is_owed({name: values[year] for name, values in line.items()}) for year in range(width)):
        return
    raise BalanceSheetNotFound(
        "The accounts do not show what the company owns and what it owes, so the company cannot be valued. "
        "Add its balance sheet to the same file as the profit and loss account."
    )


def _capital_spending(line: Dict[str, Series], has_balances: List[bool]) -> tuple[Series, bool]:
    if last_reported(line["capex"]) is not None:
        return line["capex"], False
    assets = [owned if known else None for owned, known in zip(line["net_fixed_assets"], has_balances)]
    depreciation = line["depreciation"]
    spending: Series = [None] * len(assets)
    for i in range(1, len(assets)):
        change = _all_or_none(assets[i], depreciation[i])
        if change is not None and assets[i - 1] is not None:
            spending[i] = max(0.0, change - assets[i - 1])
    return spending, last_reported(spending) is not None


def require_operating_profit(hist: Dict[str, Any]) -> None:
    """Refuse accounts whose latest year has no operating profit to forecast from."""
    revenue = numbers(hist.get("revenue"), len(hist.get("revenue") or []))
    latest = last_reported(revenue)
    if latest is not None and numbers(hist.get("ebitda"), len(revenue))[latest] is None:
        raise OperatingProfitNotFound(
            "The accounts show no operating profit for the latest year, and there are not enough lines to work it out, "
            "so the company cannot be valued."
        )
