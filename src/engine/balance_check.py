"""Whether the balance sheet balances in every year, reported and forecast."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from src.engine.history import numbers

BALANCE_TOLERANCE = 1e-4
ASSET_LINES = ("cash", "receivables", "inventory", "net_fixed_assets", "other_assets")
CLAIM_LINES = ("payables", "debt", "other_liabilities", "share_capital", "retained_earnings")


def largest_balance_difference(history: Mapping[str, Any], model: Any) -> float | None:
    """The most that assets differ from liabilities plus equity in any year, or None without a forecast to compare.

    The lines are added up as in the workbook's balance check, where a blank counts as nothing. The latest
    reported year is where the forecast starts, so a difference there shows in every forecast year.
    """
    width = len(history.get("periods") or [])

    def total(lines: Sequence[str], year: int) -> float:
        return sum(numbers(history.get(line), width)[year] or 0.0 for line in lines)

    earlier = [abs(total(ASSET_LINES, year) - total(CLAIM_LINES, year)) for year in range(width - 1)]
    forecast = [abs(float(assets) - float(claims)) for assets, claims
                in zip(getattr(model, "bs_total_assets", ()), getattr(model, "bs_total_liab_equity", ()))]
    return round(max([*earlier, *forecast]), 6) if forecast else None


def check_record(largest: float | None) -> dict[str, Any]:
    """The result of the balance check as the certificate record keeps it and the page shows it."""
    passed = None if largest is None else largest < BALANCE_TOLERANCE
    status = {None: "NOT_RUN", True: "PASSED", False: "DISCREPANCY_DETECTED"}[passed]
    return {
        "all_passed": bool(passed),
        "overall_status": status,
        "max_discrepancy": largest,
        "checks": [{"name": "Balance Sheet Identity (Assets = Liabilities + Equity)", "passed": passed,
                    "max_discrepancy": largest}],
    }
