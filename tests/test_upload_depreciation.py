"""The yearly depreciation in the forecast of an uploaded company."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import pytest

from src.engine.drivers import DEFAULT_DEPRECIATION_RATE, DriverCalibrator, ProjectedDrivers
from src.engine.orchestrator import ModelOrchestrator

ASSUMED = "No depreciation rate can be measured from the accounts: 10% is assumed."
Line = List[Optional[float]]


def _drivers(assets: Line, depreciation: Line, cash: Optional[Line] = None) -> ProjectedDrivers:
    """Drivers of a company with sales of 1,000, an operating margin of 20% and, unless told otherwise, cash in every year."""
    years = len(assets)
    return DriverCalibrator().calibrate({"revenue": [1000] * years, "ebitda": [200] * years, "pbt": [100] * years, "tax": [25] * years,
                                         "capex": [50] * years, "cash": cash or [50] * years, "net_fixed_assets": assets,
                                         "depreciation": depreciation})


def _forecast(assets: Line, depreciation: Line, **changes: Any) -> Dict[str, Any]:
    """The Base case of a company without debt whose sales, unless told otherwise, stay the same."""
    company = {"revenue": [400, 400], "cogs": [200, 200], "ebitda": [80, 80], "interest": [0, 0], "cash": [100, 60], "debt": [0, 0], "capex": [10, 40],
               "net_fixed_assets": assets, "depreciation": depreciation, "share_capital": [100 + assets[0], 60 + assets[1]], "periods": ["FY24", "FY25"]}
    return ModelOrchestrator().run({**company, **changes})["Base"]


@pytest.mark.parametrize("assets, depreciation, rate", [
    ([200, 210], [30, 30], 30 / 205),
    ([10, 210], [1, 20], 20 / 110),
    ([2, 210], [0, 30], 30 / 106),
    ([0, 210], [0, 21], 21 / 105),
    ([100, 200, 300], [5, 15, 50], 65 / 400),
], ids=["steady", "most bought during the year", "nearly all bought during the year", "first equipment", "three years"])
def test_depreciation_is_measured_on_the_average_assets_of_the_year(assets: Line, depreciation: Line, rate: float) -> None:
    drivers = _drivers(assets, depreciation)
    assert drivers.depreciation_rate == pytest.approx(rate)
    assert drivers.avg_ebitda_margin == 0.2
    assert drivers.notes == ()


@pytest.mark.parametrize("assets, depreciation, rate", [
    ([None, 200, 220], [90, 90, 21], 21 / 210),
    ([100, 200, 300], [90, None, 50], 50 / 250),
], ids=["assets not given", "depreciation not given"])
def test_a_year_that_is_not_complete_is_left_out(assets: Line, depreciation: Line, rate: float) -> None:
    assert _drivers(assets, depreciation).depreciation_rate == pytest.approx(rate)


def test_a_balance_sheet_of_zeros_is_not_a_year_without_assets() -> None:
    assert _drivers([0, 200, 220], [0, 90, 21], cash=[0, 50, 50]).depreciation_rate == pytest.approx(21 / 210)


@pytest.mark.parametrize("assets, depreciation, cash", [
    ([200], [30], [50]),
    ([0, 200], [0, 30], [0, 50]),
    ([200, 220], [None, None], [50, 50]),
], ids=["one year", "one year after zeros", "depreciation not given"])
def test_the_reports_name_the_rate_if_it_is_assumed(assets: Line, depreciation: Line, cash: Line) -> None:
    drivers = _drivers(assets, depreciation, cash)
    assert drivers.depreciation_rate == DEFAULT_DEPRECIATION_RATE
    assert drivers.avg_ebitda_margin == 0.2
    assert ASSUMED in drivers.notes


def test_without_fixed_assets_depreciation_is_measured_over_the_years_of_the_margin() -> None:
    assert _drivers([None] * 4, [200, 50, 50, 50]).avg_ebitda_margin == pytest.approx(0.15)


def test_a_company_without_fixed_assets_and_depreciation_needs_no_note() -> None:
    assert _drivers([None, None], [None, None]).notes == ()


def test_depreciation_the_assets_cannot_explain_stays_a_cost() -> None:
    drivers = _drivers([20, 20], [50, 50])
    assert drivers.depreciation_rate == 1.0
    assert drivers.avg_ebitda_margin == pytest.approx(0.2 - 30 / 1000)
    assert drivers.notes == ("The fixed assets in the accounts do not explain all depreciation. "
                             "The rest, 3.0% of sales, is taken off the measured operating margin.",)


def test_depreciation_without_any_fixed_assets_stays_a_cost() -> None:
    drivers = _drivers([0, 0], [40, 40])
    assert drivers.avg_ebitda_margin == pytest.approx(0.2 - 40 / 1000)
    assert ASSUMED not in drivers.notes


def test_the_forecast_keeps_the_reported_profit_when_assets_do_not_explain_depreciation() -> None:
    first_year = _forecast([20, 20], [50, 50], capex=[50, 50])["model_output"]
    assert first_year.is_depreciation[0] == pytest.approx(20)
    assert first_year.is_ebit[0] == pytest.approx(80 - 50)


@pytest.mark.parametrize("assets, depreciation", [([10, 210], [1, 20]), ([2, 210], [0, 30]), ([20, 20], [50, 50])])
def test_a_forecast_never_wears_out_more_than_the_company_owns(assets: Line, depreciation: Line) -> None:
    model = _forecast(assets, depreciation, revenue=[300, 400])["model_output"]
    assert min(model.bs_nfa) >= 0
    assert min(model.is_depreciation) >= 0


def test_when_the_equipment_was_bought_does_not_decide_the_value() -> None:
    before, during = (_forecast(assets, [30, 30])["dcf_results"]["price_per_share"] for assets in ([200, 210], [2, 210]))
    assert during == pytest.approx(before, rel=0.25)
