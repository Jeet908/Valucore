"""The two automatic checks run on every model, and the one way every report words them.

The software compares its own figures and no auditor is involved, so none of this may read as an audit.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from financial_engine.core.accounting import BANK_EQUITY_CHECK, difference_text
from src.engine.balance_check import BALANCE_TOLERANCE

BALANCE_CHECK = "Balance sheet balances in every year"
FORMULA_CHECK = "Excel formulas scanned for errors"
NOT_AN_AUDIT = "These are automatic checks run by the ValuCore software. This is not an audit."
IN_A_SENTENCE = {  # when the check did not run, passed, failed
    BALANCE_CHECK: {None: "balance sheet not checked", True: "balance sheet balances in every year",
                    False: "balance sheet does not balance in every year"},
    BANK_EQUITY_CHECK: {None: "forecast equity not checked",
                        True: "equity grows by profit less payouts in every forecast year",
                        False: "equity does not grow by profit less payouts in every forecast year"},
    FORMULA_CHECK: {None: "Excel formulas not checked", True: "no Excel formula errors", False: "Excel formula errors found"},
}


@dataclass(frozen=True)
class ModelCheck:
    """One check as it came out. `passed` is None when it did not run."""

    name: str
    passed: bool | None
    detail: str = ""

    @property
    def mark(self) -> str:
        return {None: "–", True: "✔", False: "✘"}[self.passed]

    @property
    def result(self) -> str:
        return {None: "Not run", True: "Passed", False: "Failed"}[self.passed] + self.detail


def model_checks(meta: Mapping[str, Any]) -> tuple[ModelCheck, ModelCheck]:
    """The check on the accounts and the formula scan, from what the model run recorded.

    A bank is valued on its equity and its balance sheet is not modelled, so its accounts have a check of their own.
    """
    largest, clean = meta.get("max_discrepancy"), meta.get("formula_scan_clean")
    name = BANK_EQUITY_CHECK if meta.get("is_bank") else BALANCE_CHECK
    accounts = ModelCheck(name, None) if largest is None else ModelCheck(
        name, float(largest) < BALANCE_TOLERANCE, f" (largest difference {difference_text(float(largest))})")
    return accounts, ModelCheck(FORMULA_CHECK, None if clean is None else bool(clean))


def checks_heading(passed: bool) -> str:
    return "Model checks passed" if passed else "Model checks need review"


def checks_line(meta: Mapping[str, Any], passed: bool) -> str:
    """Both checks in one sentence, for the top of a report."""
    found = (IN_A_SENTENCE[check.name][check.passed] + check.detail for check in model_checks(meta))
    return f"{checks_heading(passed)}: {', '.join(found)}"
