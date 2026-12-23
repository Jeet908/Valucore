"""After the forecast, working capital grows at the long-run rate, not at the last forecast year's pace."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from financial_engine.core.config import ModelConfiguration
from financial_engine.engine import FinancialEngine
from financial_engine.valuation.market_implied import market_implied_check
from financial_engine.valuation.terminal import EndingWorkingCapital
from src.engine.orchestrator import ModelOrchestrator
from src.engine.upload_sensitivity import page_figures

ROOT = Path(__file__).resolve().parents[1]
LONG_RUN = 0.05


def _config(last_growth: float = 0.08, extra_year: bool = False, follow: bool = True) -> dict:
    """A company whose customers owe it money and which owes much more than its supplier bills."""
    data = ModelConfiguration().to_dict()
    owed = [150.0, 170.0, 200.0]
    hist, plan = data["historicals"], data["assumptions"]
    data["historicals"] = {**hist, "other_liabilities": owed,
                           "net_fixed_assets": [n + o for n, o in zip(hist["net_fixed_assets"], owed)]}
    plan = {**plan, "revenue_growth": [0.12, 0.11, 0.10, 0.09, last_growth], "other_liabilities_follow_revenue": follow}
    if extra_year:
        plan = {key: [*value, value[-1]] if isinstance(value, list) else value for key, value in plan.items()}
        plan["revenue_growth"][-1] = LONG_RUN
        data["metadata"]["projection_years"] = [*data["metadata"]["projection_years"], "FY31E"]
    return {**data, "assumptions": plan}


def _solve(config: dict, **options):
    return FinancialEngine(ModelConfiguration.from_dict(config)).solve(
        **{"run_mc": False, "run_scenarios": False, **options})


def _value_per_share(dcf, next_year_cash: float) -> float:
    present = sum(cash / (1 + dcf.wacc) ** year for year, cash in enumerate(dcf.fcff, start=1))
    present += next_year_cash / (dcf.wacc - LONG_RUN) / (1 + dcf.wacc) ** len(dcf.fcff)
    return (present - dcf.base_debt + dcf.base_cash) / dcf.shares_outstanding


@pytest.mark.parametrize("follow", [True, False])
def test_the_ending_assumes_the_working_capital_a_further_year_would_need(follow):
    dcf = _solve(_config(follow=follow)).dcf_result
    further_year = _solve(_config(extra_year=True, follow=follow)).dcf_result.delta_nwc_deduction[5]
    cash_before = dcf.fcff[-1] + dcf.delta_nwc_deduction[-1]
    assert dcf.ending_working_capital.balance * LONG_RUN == pytest.approx(further_year)
    assert dcf.value_per_share == pytest.approx(_value_per_share(dcf, cash_before * (1 + LONG_RUN) - further_year))


def test_a_company_already_growing_at_the_long_run_rate_keeps_its_value():
    dcf = _solve(_config(last_growth=LONG_RUN)).dcf_result
    assert dcf.value_per_share == pytest.approx(_value_per_share(dcf, dcf.fcff[-1] * (1 + LONG_RUN)))


def test_amounts_owed_that_never_grow_bring_in_no_cash_after_the_forecast():
    growing, held = _solve(_config()), _solve(_config(follow=False))
    working_capital = held.working_capital.net_working_capital[-1]
    assert held.dcf_result.ending_working_capital.balance == pytest.approx(working_capital)
    assert growing.dcf_result.ending_working_capital.balance == pytest.approx(
        working_capital - growing.balance_sheet.other_liabilities[-1])


def test_table_simulation_and_market_check_use_the_issued_value():
    model = _solve(_config(), run_mc=True, mc_iterations=4000)
    dcf, issued = model.dcf_result, model.value_per_share
    assert model.sensitivity.matrix[2][2] == pytest.approx(issued, rel=1e-12)
    assert model.monte_carlo.median_price == pytest.approx(issued, rel=0.02)
    # Asked what today's price implies when that price is the model's own value, it gives the model's own rates.
    check = market_implied_check(dcf, issued)
    assert check.implied_wacc == pytest.approx(dcf.wacc, abs=1e-9)
    assert check.implied_terminal_growth == pytest.approx(LONG_RUN, abs=1e-9)


def test_growth_implied_by_the_exit_multiple_reproduces_it():
    dcf = _solve(_config()).dcf_result
    growth = dcf.implied_terminal_growth_from_multiple
    cash = dcf.ending_working_capital.next_year_cash(dcf.fcff[-1], growth)
    assert cash / (dcf.wacc - growth) == pytest.approx(dcf.terminal_value_multiple)


def _upload_scenario() -> dict:
    accounts = json.loads((ROOT / "tests" / "fixtures" / "ind_as_fixture.json").read_text(encoding="utf-8"))
    return ModelOrchestrator().run(accounts, scenarios=["Base"])["Base"]


def test_an_uploads_ending_assumes_long_run_growth_in_working_capital():
    base = _upload_scenario()
    model, dcf, flows = base["model_output"], base["dcf_results"], base["ufcf"]
    closing = [r + i - p for r, i, p in zip(model.bs_receivables, model.bs_inventory, model.bs_payables)]
    growth, rate = dcf["terminal_growth_rate"], dcf["wacc"]
    next_year = (flows[-1] + closing[-1] - closing[-2]) * (1 + growth) - closing[-1] * growth
    assert base["terminal_value"] == pytest.approx(next_year / (rate - growth))
    assert dcf["sensitivity_matrix"][2][2] == pytest.approx(dcf["price_per_share"], rel=1e-12)
    _, simulation = page_figures(base, None)
    assert simulation["median_price"] == pytest.approx(dcf["price_per_share"], rel=0.02)


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_the_results_page_recalculates_the_issued_value(tmp_path):
    base = _upload_scenario()
    table, _ = page_figures(base, None)
    # A result saved before this figure was sent must still give the value issued then.
    earlier = {key: value for key, value in table.items() if key != "ending_working_capital"}
    saved = tmp_path / "tables.json"
    saved.write_text(json.dumps([table, earlier]), encoding="utf-8")
    run = subprocess.run([shutil.which("node"), str(ROOT / "tests" / "js" / "value_grid.mjs"), str(saved)],
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    now, before = json.loads(run.stdout)
    dcf, flows = base["dcf_results"], base["ufcf"]
    assert now[2][2] == pytest.approx(dcf["price_per_share"], rel=1e-9)
    assert now[0][0] == pytest.approx(dcf["sensitivity_matrix"][0][0], rel=1e-9)
    rate, growth = dcf["wacc"], dcf["terminal_growth_rate"]
    value = sum(cash / (1 + rate) ** year for year, cash in enumerate(flows, start=1))
    value += flows[-1] * (1 + growth) / (rate - growth) / (1 + rate) ** len(flows)
    assert before[2][2] == pytest.approx((value - dcf["net_debt"]) / dcf["shares"], rel=1e-9)


def test_without_working_capital_cash_simply_grows():
    assert EndingWorkingCapital().next_year_cash(100.0, 0.03) == pytest.approx(103.0)
