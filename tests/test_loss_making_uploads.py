"""Averages and cases for uploaded companies that make losses, or that hardly sold anything in their first year."""
from __future__ import annotations

from typing import Any, Dict, List

import pytest

from src.engine.drivers import DriverCalibrator, ProjectedDrivers
from src.engine.orchestrator import ModelOrchestrator

FIRST_SALES = {"revenue": [10, 990], "cogs": [20, 480], "ebitda": [-100, 90], "receivables": [30, 70], "inventory": [20, 30], "payables": [15, 35],
               "capex": [30, -70]}
CASES = ("Bear", "Base", "Bull")
NOTE = ("The company makes losses, and faster growth would only make them larger. The Bull and Bear cases therefore use the same sales growth "
        "as the Base case and differ in margins and capital spending.")


def _drivers(**lines: List[Any]) -> ProjectedDrivers:
    return DriverCalibrator().calibrate({**FIRST_SALES, **lines})


def _company(margin: float, sales: tuple = (1000, 1200), **lines: List[Any]) -> Dict[str, Any]:
    """Accounts of a company with this operating margin in every year."""
    part = lambda share: [amount * share for amount in sales]  # noqa: E731
    return {"revenue": [*sales], "cogs": part(0.6), "ebitda": part(margin), "depreciation": part(0.02), "interest": part(0), "pbt": part(margin - 0.02),
            "tax": part(0), "pat": part(margin - 0.02), "cash": part(0.1), "receivables": part(0.1), "inventory": part(0.1), "payables": part(0.1),
            "net_fixed_assets": part(0.2), "capex": part(0.03), "debt": part(0), "share_capital": part(0.4), "retained_earnings": part(0),
            "periods": ["FY24", "FY25"], **lines}


def _cases(company: Dict[str, Any], **settings: Any) -> List[Dict[str, Any]]:
    result = ModelOrchestrator().run(company, **settings)
    return [result[name] for name in CASES]


# ---- Averages ----

@pytest.mark.parametrize("name, expected", [
    ("avg_ebitda_margin", -10 / 1000), ("avg_gross_margin", 500 / 1000), ("dso_days", 365 * 100 / 1000), ("dii_days", 365 * 50 / 500),
    ("dpo_days", 365 * 50 / 500), ("capex_intensity", 100 / 1000)])
def test_a_year_with_few_sales_counts_for_little(name: str, expected: float) -> None:
    assert getattr(_drivers(), name) == pytest.approx(expected)


def test_a_year_without_the_line_is_left_out_with_its_sales() -> None:
    drivers = _drivers(revenue=[900, 1000, 1100], cogs=[500, 500, 500], ebitda=[None, 230, 270], receivables=[90, None, 110], capex=[None, None, 55])
    assert drivers.avg_ebitda_margin == pytest.approx(500 / 2100)
    assert drivers.dso_days == pytest.approx(365 * 200 / 2000)
    assert drivers.capex_intensity == pytest.approx(55 / 1100)


def test_margins_look_back_three_years_and_balances_over_all() -> None:
    drivers = _drivers(revenue=[1000, 100, 200, 300], cogs=[0, 50, 100, 150], ebitda=[900, 10, 20, 60], receivables=[300, 10, 20, 30], inventory=[0] * 4,
                       payables=[0] * 4)
    assert (drivers.avg_ebitda_margin, drivers.avg_gross_margin) == pytest.approx((90 / 600, 300 / 600))
    assert drivers.dso_days == pytest.approx(365 * 360 / 1600)


def test_without_any_operating_profit_the_usual_margin_stands_in() -> None:
    """The model refuses such accounts unless the valuer gives the margin, which then replaces this one."""
    assert _drivers(ebitda=[None, None]).avg_ebitda_margin == 0.18


def test_a_company_with_the_same_margin_every_year_keeps_it() -> None:
    drivers = _drivers(revenue=[100, 700, 300], cogs=[60, 420, 180], ebitda=[20, 140, 60], receivables=[10, 70, 30])
    assert (drivers.avg_ebitda_margin, drivers.avg_gross_margin, drivers.dso_days) == pytest.approx((0.2, 0.4, 36.5))


# ---- Bear, Base and Bull ----

@pytest.mark.parametrize("margin", [-2.35, -0.25, -0.03, 0.01, 0.2])
@pytest.mark.parametrize("sales", [(1000, 1300), (1000, 1010), (1000, 700)], ids=["growing", "steady", "falling"])
def test_bear_is_worth_less_and_bull_more_than_base(margin: float, sales: tuple) -> None:
    bear, base, bull = (case["dcf_results"]["price_per_share"] for case in _cases(_company(margin, sales)))
    assert bear < base < bull


def test_the_cases_of_a_loss_maker_differ_in_margins_and_spending_only() -> None:
    cases = _cases(_company(-0.25))
    drivers = [case["drivers"] for case in cases]
    assert [d.revenue_growth for d in drivers] == [d.revenue_cagr for d in drivers] == pytest.approx([0.2] * 3)
    assert [d.avg_ebitda_margin for d in drivers] == pytest.approx([-0.27, -0.25, -0.23])
    assert [d.avg_gross_margin for d in drivers] == pytest.approx([0.38, 0.40, 0.42])
    assert [d.capex_intensity for d in drivers] == pytest.approx([0.04, 0.03, 0.02])
    assert all(NOTE in case["model_notes"] for case in cases)


@pytest.mark.parametrize("margin", [0.2, 0.01, 0.0])
def test_the_cases_of_a_company_without_losses_differ_in_growth_too(margin: float) -> None:
    cases = _cases(_company(margin))
    assert [case["drivers"].revenue_growth for case in cases] == pytest.approx([0.17, 0.20, 0.23])
    assert [case["drivers"].avg_ebitda_margin for case in cases] == pytest.approx([margin - 0.02, margin, margin + 0.02])
    assert not any(NOTE in case["model_notes"] for case in cases)


def test_sales_that_fall_fast_do_not_fall_slower_in_the_bear_case() -> None:
    growth = [case["drivers"].revenue_growth for case in _cases(_company(0.2, (1000, 400)))]
    assert growth == pytest.approx([-0.6, -0.6, -0.57])


@pytest.mark.parametrize("margin, given, same_growth", [(-0.25, 15, False), (0.2, -10, True)], ids=["profit expected", "loss expected"])
def test_the_margin_a_valuer_sets_decides_the_cases(margin: float, given: float, same_growth: bool) -> None:
    change = {"field": "ebitda_margin", "value_pct": given, "reason": "The new contract changes the margin of the coming years."}
    cases = _cases(_company(margin), assumption_overrides=[change])
    assert (len({case["drivers"].revenue_growth for case in cases}) == 1) is same_growth
    assert all((NOTE in case["model_notes"]) is same_growth for case in cases)
