"""Goodwill and investments do not wear out, so they are kept apart from buildings, equipment and patents."""
from __future__ import annotations

import copy
import json

import openpyxl
import pytest

from financial_engine.core.config import ModelConfiguration
from financial_engine.engine import FinancialEngine
from src.exporters.adapter import financial_model_to_engine_output
from src.ingestion.live_web_scraper import LiveWebScraper, split_fixed_assets
from tests.test_other_liabilities import _company, _histories

EQUIPMENT, PATENTS = [4.0, 4.4, 5.0, 6.0], [1.0, 1.6, 1.4, 1.2]


def _filing(**changes) -> dict:
    return {**_histories(), "reported_net_ppe": EQUIPMENT, "reported_intangibles": PATENTS, **changes}


def _scraper(tmp_path) -> LiveWebScraper:
    return LiveWebScraper(output_inbox=str(tmp_path / "inbox"), output_inputs=str(tmp_path / "inputs"))


def _solve(config: dict):
    return FinancialEngine(ModelConfiguration.from_dict(config)).solve(run_mc=False, run_scenarios=False)


def test_split_separates_assets_that_wear_out_from_the_rest():
    before = _filing()
    kept = copy.deepcopy(before)
    after = split_fixed_assets(before)
    assert after["net_fixed_assets"] == pytest.approx([5.0, 6.0, 6.4, 7.2])
    assert [a + b for a, b in zip(after["net_fixed_assets"], after["other_assets"])] == pytest.approx(before["net_fixed_assets"])
    assert before == kept, "the filings passed in must not be changed"
    assert split_fixed_assets(after) == after, "splitting twice must change nothing"


def test_split_never_gives_a_negative_balance():
    after = split_fixed_assets({"net_fixed_assets": [5.0, 5.0], "reported_net_ppe": [4.0, 0.0], "reported_intangibles": [3.0, 2.0]})
    assert after["net_fixed_assets"] == [5.0, 2.0]
    assert after["other_assets"] == [0.0, 3.0]


def test_only_assets_that_wear_out_are_depreciated(tmp_path):
    config = _scraper(tmp_path)._build_engine_config(_company(split_fixed_assets(_filing())))
    # Depreciation over the average balance, all years together: (0.28 + 0.34 + 0.86) / (5.5 + 6.2 + 6.8)
    assert config["assumptions"]["depreciation_pct_opening_nb"] == [pytest.approx(1.48 / 18.5, abs=1e-4)] * 5
    model = _solve(config)
    assert model.fixed_assets.opening_net_block[0] == pytest.approx(7.2)
    sheet, held = model.balance_sheet, config["historicals"]["other_assets"][-1]
    assert sheet.other_assets[4:] == [held] * 5
    assert sheet.total_assets[3] == pytest.approx(31.0)
    assert all(abs(check) < 1e-9 for check in sheet.balance_check)
    assert "stay at their latest balance" in config["metadata"]["description"]


def test_a_large_purchase_does_not_make_old_wear_look_extreme(tmp_path):
    """Patents bought late in the year have hardly been written down yet."""
    config = _scraper(tmp_path)._build_engine_config(
        _company(split_fixed_assets(_filing(reported_net_ppe=[0.8, 0.8, 0.8, 1.0], reported_intangibles=[0.4, 0.4, 0.4, 8.0]))))
    assert config["assumptions"]["depreciation_pct_opening_nb"][0] == pytest.approx(1.48 / (1.2 + 1.2 + 5.1), abs=1e-4)


def test_wear_stays_a_cost_when_the_accounts_show_nothing_to_wear_out(tmp_path):
    none = [0.0] * 4
    shown = _scraper(tmp_path)._build_engine_config(_company(split_fixed_assets(_filing())))
    absent = _scraper(tmp_path)._build_engine_config(
        _company(split_fixed_assets(_filing(reported_net_ppe=none, reported_intangibles=none))))
    assert absent["assumptions"]["depreciation_pct_opening_nb"] == [0.0] * 5
    share = sum(_histories()["depreciation"][1:]) / sum(_histories()["revenue"][1:])
    extra = absent["assumptions"]["other_opex_pct_revenue"][0] - shown["assumptions"]["other_opex_pct_revenue"][0]
    assert extra == pytest.approx(share, abs=2e-4)


@pytest.mark.parametrize("size", [1.0, 0.01])  # the second has sales far below one billion
@pytest.mark.parametrize("share", [0.005, 0.0823, 0.406])
def test_spending_is_forecast_at_the_share_of_sales_the_company_reported(tmp_path, share, size):
    """Oracle spends 40% of its sales and Broadcom 1%, so neither may be moved to a usual range."""
    filing = {key: [value * size for value in line] for key, line in _filing().items()}
    unevenly = [share * sum(filing["revenue"]) * part for part in (0.1, 0.2, 0.3, 0.4)]
    config = _scraper(tmp_path)._build_engine_config(_company(split_fixed_assets({**filing, "capex": unevenly})))
    assert config["assumptions"]["capex_pct_revenue"] == [pytest.approx(share, abs=1e-4)] * 5
    model = _solve(config)
    assert model.fixed_assets.capex[-1] == pytest.approx(share * model.income_statement.revenue[-1], rel=0.02)
    assert all(abs(check) < 1e-9 for check in model.balance_sheet.balance_check)


def test_other_assets_held_flat_do_not_change_the_value():
    plain = ModelConfiguration().to_dict()
    holding = copy.deepcopy(plain)
    extra = [40.0, 45.0, 50.0]
    holding["historicals"]["other_assets"] = extra
    holding["historicals"]["retained_earnings"] = [r + e for r, e in zip(plain["historicals"]["retained_earnings"], extra)]
    a, b = _solve(plain), _solve(holding)
    assert b.value_per_share == pytest.approx(a.value_per_share, rel=1e-12)
    assert b.config.to_dict()["historicals"]["other_assets"] == extra
    assert a.balance_sheet.other_assets == [0.0] * 8
    assert all(abs(check) < 1e-9 for check in b.balance_sheet.balance_check)


def test_reports_receive_the_line():
    config = ModelConfiguration().to_dict()
    config["historicals"]["other_assets"] = [40.0, 45.0, 50.0]
    model = FinancialEngine(ModelConfiguration.from_dict(config)).solve(mc_iterations=20)
    line = financial_model_to_engine_output(model)["Base"]["balance_sheet"]["other_assets"]
    assert list(line.values()) == [40.0, 45.0, 50.0, 50.0, 50.0, 50.0, 50.0, 50.0]


def test_filings_saved_in_the_old_layout_are_split_when_loaded(tmp_path):
    scraper = _scraper(tmp_path)
    old = {key: value for key, value in _filing().items() if key != "reported_intangibles"}
    saved = {**_company(old), "data_source": "Yahoo", "_cached_epoch": 1.0}
    scraper._cache_path_for("MADE").write_text(json.dumps(saved), encoding="utf-8")
    loaded = scraper._load_cached_company("MADE", max_age_hours=0)["historicals"]
    assert loaded["net_fixed_assets"] == EQUIPMENT
    assert loaded["other_assets"][-1] == pytest.approx(31.0 - 2.5 - 3.6 - 6.0)


def test_the_filing_workbook_shows_both_lines_and_adds_up(tmp_path):
    zeros = [0.0] * 4
    extra = {key: zeros for key in ("reported_net_income", "total_liabilities", "total_equity", "operating_cash_flow",
                                    "investing_cash_flow", "financing_cash_flow")}
    company = {"data_source": "Yahoo", **_company({**split_fixed_assets(_filing()), **extra, "other_liabilities": zeros,
                        "total_assets": [14.5, 20.0, 23.6, 31.0]})}
    path = tmp_path / "filing.xlsx"
    _scraper(tmp_path)._export_excel_workbook(company, str(path))
    sheet = openpyxl.load_workbook(path)["Balance Sheet"]
    rows = {str(row[0].value): [c.value for c in row[1:5]] for row in sheet.iter_rows() if row[0].value}
    assert rows["Net Fixed Assets (PP&E and Intangibles)"][-1] == pytest.approx(7.2)
    assert rows["Goodwill, Investments & Other Assets"][-1] == pytest.approx(17.7)
    assert rows["TOTAL ASSETS"][-1] == pytest.approx(31.0)
