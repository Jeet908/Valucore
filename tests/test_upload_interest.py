"""The interest rate and debt repayments in the forecast of an uploaded company."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import pytest

from src.engine.drivers import DEFAULT_INTEREST_RATE, DriverCalibrator, ProjectedDrivers
from src.engine.orchestrator import ModelOrchestrator

NOTE = "No interest rate can be measured from the accounts: 9% is assumed."
Line = List[Optional[float]]


def _drivers(debt: Line, interest: Line, cash: Optional[Line] = None) -> ProjectedDrivers:
    """Drivers of a company with cash in every year, unless told otherwise, so that every year has a balance sheet."""
    return DriverCalibrator().calibrate({"revenue": [1000] * len(debt), "debt": debt, "interest": interest, "cash": cash or [50] * len(debt)})


@pytest.mark.parametrize("debt, interest, rate", [
    ([100, 200, 300], [2, 15, 25], 40 / 400),
    ([200, 100], [50, 12], 12 / 150),
    ([100, 0], [10, 4], 4 / 50),
    ([0, 100], [0, 5], 5 / 50),
    ([100, 100, 0, 0], [8, 7, 3, 0], 10 / 150),
], ids=["growing", "falling", "paid back", "first loan", "no debt any more"])
def test_interest_is_measured_on_the_debt_of_its_own_year(debt: Line, interest: Line, rate: float) -> None:
    assert _drivers(debt, interest).interest_rate == pytest.approx(rate)


def test_a_year_with_little_debt_counts_for_little() -> None:
    assert _drivers([1, 3, 397], [1, 3, 17]).interest_rate == pytest.approx(20 / 202)


@pytest.mark.parametrize("debt, interest, rate", [
    ([200], [14], 0.07),
    ([None, 200], [None, 14], 0.07),
    ([50, 60], [5, None], 0.1),
], ids=["one year", "one year with a balance sheet", "interest in the first year only"])
def test_a_year_without_opening_debt_counts_if_there_is_no_other(debt: Line, interest: Line, rate: float) -> None:
    drivers = _drivers(debt, interest)
    assert drivers.interest_rate == pytest.approx(rate)
    assert NOTE not in drivers.notes


def test_a_balance_sheet_of_zeros_is_not_a_year_without_debt() -> None:
    drivers = _drivers([0, 100, 80], [0, 30, 9], cash=[0, 50, 50])
    assert drivers.interest_rate == pytest.approx(9 / 90)
    assert drivers.debt_repayment_annual == 20
    assert _drivers([0, 200], [0, 14], cash=[0, 50]).interest_rate == pytest.approx(0.07)


def test_a_company_that_had_no_debt_yet_repaid_none() -> None:
    assert _drivers([0, 100, 80], [0, 5, 9]).debt_repayment_annual == 10


@pytest.mark.parametrize("debt, interest, rate, noted", [
    ([100, 100], [None, None], DEFAULT_INTEREST_RATE, True),
    ([0, 0], [0, 0], DEFAULT_INTEREST_RATE, False),
    ([None, None], [None, None], DEFAULT_INTEREST_RATE, False),
    ([100, 100], [0, 0], 0.0, False),
], ids=["interest not given", "no debt", "nothing given", "a loan without interest"])
def test_the_reports_name_the_rate_only_if_it_is_assumed(debt: Line, interest: Line, rate: float, noted: bool) -> None:
    drivers = _drivers(debt, interest)
    assert drivers.interest_rate == rate
    assert (NOTE in drivers.notes) is noted


def _forecast(interest: Line) -> Dict[str, Any]:
    company = {"revenue": [1000, 1100, 1200], "cogs": [600, 660, 720], "ebitda": [200, 220, 240], "depreciation": [20, 22, 24], "interest": interest,
               "cash": [50, 60, 70], "net_fixed_assets": [200, 220, 240], "debt": [100, 200, 300], "share_capital": [150, 80, 10],
               "periods": ["FY23", "FY24", "FY25"]}
    return ModelOrchestrator().run(company)["Base"]


def test_the_forecast_charges_the_rate_on_the_debt_the_company_has() -> None:
    assert _forecast([2, 15, 25])["model_output"].is_interest[0] == pytest.approx(300 * 0.1)


def test_interest_changes_the_profit_but_not_the_value_while_there_is_a_profit() -> None:
    cheap, dear = _forecast([2, 6, 10]), _forecast([2, 15, 25])
    assert cheap["model_output"].is_pat[0] > dear["model_output"].is_pat[0] > 0
    assert cheap["dcf_results"]["price_per_share"] == pytest.approx(dear["dcf_results"]["price_per_share"])
