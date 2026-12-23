"""After the forecast everything grows at the long-run rate: sales, working capital and fixed assets."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from financial_engine.core.config import ModelConfiguration
from financial_engine.engine import FinancialEngine
from financial_engine.valuation.market_implied import market_implied_check
from financial_engine.valuation.terminal import YearAfterForecast
from src.engine.orchestrator import ModelOrchestrator
from src.engine.upload_sensitivity import page_figures

ROOT = Path(__file__).resolve().parents[1]
LONG_RUN = 0.05


def _config(last_growth: float = 0.08, follow: bool = True, capex: float = 0.09) -> dict:
    """A company investing far more than its assets wear out, and which owes much more than its supplier bills."""
    data = ModelConfiguration().to_dict()
    owed = [150.0, 170.0, 200.0]
    hist, plan = data["historicals"], data["assumptions"]
    data["historicals"] = {**hist, "other_liabilities": owed,
                           "net_fixed_assets": [n + o for n, o in zip(hist["net_fixed_assets"], owed)]}
    plan = {**plan, "revenue_growth": [0.12, 0.11, 0.10, 0.09, last_growth], "capex_pct_revenue": [capex] * 5,
            "other_liabilities_follow_revenue": follow}
    return {**data, "assumptions": plan}


def _with_more_years(config: dict, model, years: int) -> dict:
    """The same company forecast further at the long-run rate, spending what keeps its assets growing at that rate."""
    plan = {key: [*value, *value[-1:] * years] if isinstance(value, list) else value
            for key, value in config["assumptions"].items()}
    wear = plan["depreciation_pct_opening_nb"][-1]
    assets, revenue = model.fixed_assets.closing_net_block[-1], model.income_statement.revenue[-1]
    plan["revenue_growth"] = [*config["assumptions"]["revenue_growth"], *[LONG_RUN] * years]
    # Assets and sales grow together from here, so the share of sales spent stays the same.
    plan["capex_pct_revenue"] = [*config["assumptions"]["capex_pct_revenue"],
                                 *[assets * (wear + LONG_RUN) / (revenue * (1 + LONG_RUN))] * years]
    labels = [*config["metadata"]["projection_years"], *[f"FY{31 + i}E" for i in range(years)]]
    return {**config, "assumptions": plan, "metadata": {**config["metadata"], "projection_years": labels}}


def _solve(config: dict, **options):
    return FinancialEngine(ModelConfiguration.from_dict(config)).solve(
        **{"run_mc": False, "run_scenarios": False, **options})


@pytest.mark.parametrize("follow", [True, False])
@pytest.mark.parametrize("capex", [0.01, 0.09])
def test_forecasting_further_at_the_long_run_rate_changes_nothing(follow, capex):
    config = _config(follow=follow, capex=capex)
    model = _solve(config)
    longer = _solve(_with_more_years(config, model, 3))
    assert longer.dcf_result.fcff[5] == pytest.approx(model.dcf_result.first_cash_flow_after_forecast)
    assert longer.dcf_result.fcff[6] == pytest.approx(longer.dcf_result.fcff[5] * (1 + LONG_RUN))
    assert longer.value_per_share == pytest.approx(model.value_per_share)
    assert longer.is_balanced


def test_spending_after_the_forecast_replaces_wear_and_adds_long_run_growth():
    model = _solve(_config())
    dcf, assets = model.dcf_result, model.fixed_assets.closing_net_block[-1]
    wear = model.config.assumptions.depreciation_pct_opening_nb[-1] * assets
    tax = model.config.assumptions.tax_rate[-1]
    ebitda = model.income_statement.ebitda[-1] * (1 + LONG_RUN)
    owed = model.balance_sheet.other_liabilities[-1]
    working_capital = model.working_capital.net_working_capital[-1] - owed
    expected = (ebitda - wear) * (1 - tax) + wear - (wear + assets * LONG_RUN) - working_capital * LONG_RUN
    assert dcf.first_cash_flow_after_forecast == pytest.approx(expected)


def test_amounts_owed_that_never_grow_bring_in_no_cash_after_the_forecast():
    growing, held = _solve(_config()), _solve(_config(follow=False))
    owed = growing.balance_sheet.other_liabilities[-1]
    difference = (growing.dcf_result.year_after_forecast.per_growth - held.dcf_result.year_after_forecast.per_growth)
    assert difference == pytest.approx(owed)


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
    assert dcf.year_after_forecast.cash(growth) / (dcf.wacc - growth) == pytest.approx(dcf.terminal_value_multiple)


def _upload_scenario() -> dict:
    accounts = json.loads((ROOT / "tests" / "fixtures" / "ind_as_fixture.json").read_text(encoding="utf-8"))
    return ModelOrchestrator().run(accounts, scenarios=["Base"])["Base"]


def test_an_uploads_assets_also_grow_at_the_long_run_rate():
    base = _upload_scenario()
    model, dcf = base["model_output"], base["dcf_results"]
    growth, rate = dcf["terminal_growth_rate"], dcf["wacc"]
    assets, wear = model.bs_nfa[-1], base["drivers"].depreciation_rate * model.bs_nfa[-1]
    working_capital = model.bs_receivables[-1] + model.bs_inventory[-1] - model.bs_payables[-1]
    after_tax = 1 - model.is_tax[-1] / model.is_pbt[-1]
    next_year = (model.is_ebitda[-1] * (1 + growth) - wear) * after_tax - (assets + working_capital) * growth
    assert base["terminal_value"] == pytest.approx(next_year / (rate - growth))
    assert dcf["sensitivity_matrix"][2][2] == pytest.approx(dcf["price_per_share"], rel=1e-12)
    _, simulation = page_figures(base, None)
    assert simulation["median_price"] == pytest.approx(dcf["price_per_share"], rel=0.02)


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_the_results_page_recalculates_the_issued_value(tmp_path):
    base = _upload_scenario()
    table, _ = page_figures(base, None)
    # Results saved by earlier versions must still give the value issued then.
    first = {key: value for key, value in table.items() if key != "year_after_forecast"}
    second = {**first, "ending_working_capital": {"balance": 90.0, "change": 12.0}}
    saved = tmp_path / "tables.json"
    saved.write_text(json.dumps([table, first, second]), encoding="utf-8")
    run = subprocess.run([shutil.which("node"), str(ROOT / "tests" / "js" / "value_grid.mjs"), str(saved)],
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    now, oldest, older = json.loads(run.stdout)
    dcf, flows = base["dcf_results"], base["ufcf"]
    assert now[2][2] == pytest.approx(dcf["price_per_share"], rel=1e-9)
    assert now[0][0] == pytest.approx(dcf["sensitivity_matrix"][0][0], rel=1e-9)

    rate, growth = dcf["wacc"], dcf["terminal_growth_rate"]
    for grid, next_year in ((oldest, flows[-1] * (1 + growth)), (older, (flows[-1] + 12.0) * (1 + growth) - 90.0 * growth)):
        value = sum(cash / (1 + rate) ** year for year, cash in enumerate(flows, start=1))
        value += next_year / (rate - growth) / (1 + rate) ** len(flows)
        assert grid[2][2] == pytest.approx((value - dcf["net_debt"]) / dcf["shares"], rel=1e-9)


def test_with_nothing_but_a_cash_flow_it_simply_grows():
    assert YearAfterForecast.growing(100.0).cash(0.03) == pytest.approx(103.0)
