"""A listed company's supplier bills are forecast from its costs, and everything else it owes from its revenue."""
from __future__ import annotations

import copy
import json

import pytest

from financial_engine.core.config import ModelConfiguration
from financial_engine.engine import FinancialEngine
from src.exporters.adapter import financial_model_to_engine_output
from src.ingestion.live_web_scraper import LiveWebScraper, split_payables

# Shaped like a subscription business: small supplier bills, large amounts billed in advance.
OWED = [10.482, 13.4768, 15.414, 18.468]
SUPPLIER_BILLS = [0.1323, 0.1163, 0.232, 0.29]
REVENUE = [6.8927, 8.027, 9.221, 11.48]


def _histories() -> dict:
    """The layout used before the two lines were split: every non-debt liability under payables."""
    cogs = [1.9097, 2.059, 2.451, 3.403]
    other = [4.1, 4.7, 4.8, 6.7]
    zeros = [0.0] * 4
    assets = [14.5, 20.0, 23.6, 31.0]
    cash, receivables, debt, share_capital = [1.1, 1.5, 2.3, 2.5], [2.5, 2.6, 3.0, 3.6], [2.3, 1.3, 0.3, 2.5], [0.1] * 4
    return {
        "revenue": REVENUE, "cogs": cogs, "employee_costs": zeros, "other_expenses": other,
        "depreciation": [0.28, 0.28, 0.34, 0.86], "interest": [0.03] * 4, "tax": [0.1, 0.1, 0.3, 0.2],
        "dividends": zeros, "cash": cash, "receivables": receivables, "inventory": zeros,
        "net_fixed_assets": [a - c - r for a, c, r in zip(assets, cash, receivables)],
        "payables": OWED, "reported_accounts_payable": SUPPLIER_BILLS, "debt": debt, "share_capital": share_capital,
        "retained_earnings": [a - p - d - s for a, p, d, s in zip(assets, OWED, debt, share_capital)],
        "capex": [0.15, 0.16, 0.25, 0.44],
    }


def _company(histories: dict) -> dict:
    return {
        "name": "Made-up Software Inc.", "ticker": "MADE", "exchange": "NYQ", "industry": "Software", "currency": "USD",
        "currency_unit": "USD billion", "shares_unit": "billion", "years": ["FY23A", "FY24A", "FY25A", "FY26A"],
        "shares_outstanding": 0.8, "current_market_price": 100.0, "market_cap": 80.0, "beta": 1.1, "historicals": histories,
    }


def _solve(config: dict):
    return FinancialEngine(ModelConfiguration.from_dict(config)).solve(run_mc=False, run_scenarios=False)


def test_split_separates_supplier_bills_from_everything_else_owed():
    before = _histories()
    kept = copy.deepcopy(before)
    after = split_payables(before)
    assert after["payables"] == SUPPLIER_BILLS
    assert after["other_liabilities"] == pytest.approx([a - b for a, b in zip(OWED, SUPPLIER_BILLS)])
    assert before == kept, "the filings passed in must not be changed"
    assert split_payables(after) == after, "splitting twice must change nothing"


def test_split_never_gives_a_negative_balance():
    after = split_payables({"cogs": [9.0, 9.0], "payables": [5.0, 5.0], "reported_accounts_payable": [6.0, 0.0]})
    assert after["payables"] == [5.0, 0.0]
    assert after["other_liabilities"] == [0.0, 5.0]


def test_bills_of_a_company_with_no_cost_of_sales_do_not_vanish():
    after = split_payables({"cogs": [0.0, 0.0], "payables": [5.0, 5.0], "reported_accounts_payable": [2.0, 3.0]})
    assert after["payables"] == [0.0, 0.0]
    assert after["other_liabilities"] == [5.0, 5.0]


def test_no_false_cash_outflow_in_the_first_forecast_year(tmp_path):
    scraper = LiveWebScraper(output_inbox=str(tmp_path / "inbox"), output_inputs=str(tmp_path / "inputs"))
    config = scraper._build_engine_config(_company(split_payables(_histories())))
    model = _solve(config)
    assert config["assumptions"]["payable_days"][0] == pytest.approx(0.29 / 3.403 * 365, abs=0.1)

    bills = model.balance_sheet.payables
    assert bills[4] / bills[3] == pytest.approx(model.income_statement.cogs[4] / model.income_statement.cogs[3], rel=1e-2)
    owed, revenue = model.balance_sheet.other_liabilities, model.income_statement.revenue
    assert owed[3] == pytest.approx(18.468 - 0.29)
    assert [o / r for o, r in zip(owed[3:], revenue[3:])] == pytest.approx([owed[3] / revenue[3]] * 6)
    assert model.dcf_result.fcff[0] > 0
    assert all(abs(check) < 1e-9 for check in model.balance_sheet.balance_check)
    assert model.audit_certificate.is_valid


def test_an_insurers_reserves_are_held_at_their_latest_balance(tmp_path):
    scraper = LiveWebScraper(output_inbox=str(tmp_path / "inbox"), output_inputs=str(tmp_path / "inputs"))
    config = scraper._build_engine_config({**_company(split_payables(_histories())), "industry": "Insurance - Diversified"})
    owed = _solve(config).balance_sheet.other_liabilities
    assert owed[4:] == [owed[3]] * 5
    assert "held at their latest balance" in config["metadata"]["description"]


def test_growth_in_other_liabilities_reaches_cash_flow_once():
    held = ModelConfiguration().to_dict()
    held["historicals"]["other_liabilities"] = [40.0, 45.0, 50.0]
    held["historicals"]["net_fixed_assets"] = [n + o for n, o in zip(held["historicals"]["net_fixed_assets"], [40, 45, 50])]
    growing = copy.deepcopy(held)
    growing["assumptions"]["other_liabilities_follow_revenue"] = True
    a, b = _solve(held), _solve(growing)
    revenue = b.income_statement.revenue[2:]
    added = [50.0 * (after - before) / revenue[0] for before, after in zip(revenue, revenue[1:])]
    assert [y - x for x, y in zip(a.dcf_result.fcff, b.dcf_result.fcff)] == pytest.approx(added)
    assert b.balance_sheet.cash[-1] - a.balance_sheet.cash[-1] == pytest.approx(sum(added))
    assert all(abs(check) < 1e-9 for check in b.balance_sheet.balance_check)


def test_amounts_held_flat_do_not_change_the_value():
    plain = ModelConfiguration().to_dict()
    owing = copy.deepcopy(plain)
    owing["historicals"]["other_liabilities"] = [40.0, 45.0, 50.0]
    owing["historicals"]["retained_earnings"] = [
        r - o for r, o in zip(plain["historicals"]["retained_earnings"], [40.0, 45.0, 50.0])
    ]
    a, b = _solve(plain), _solve(owing)
    assert b.value_per_share == pytest.approx(a.value_per_share, rel=1e-12)
    assert b.config.to_dict()["historicals"]["other_liabilities"] == [40.0, 45.0, 50.0]
    assert a.balance_sheet.other_liabilities == [0.0] * 8


def test_reports_receive_the_line():
    config = ModelConfiguration().to_dict()
    config["historicals"]["other_liabilities"] = [40.0, 45.0, 50.0]
    config["historicals"]["net_fixed_assets"] = [n + o for n, o in zip(config["historicals"]["net_fixed_assets"], [40, 45, 50])]
    model = FinancialEngine(ModelConfiguration.from_dict(config)).solve(mc_iterations=20)
    line = financial_model_to_engine_output(model)["Base"]["balance_sheet"]["other_liabilities"]
    assert list(line.values()) == [40.0, 45.0, 50.0, 50.0, 50.0, 50.0, 50.0, 50.0]


def test_filings_saved_in_the_old_layout_are_split_when_loaded(tmp_path):
    scraper = LiveWebScraper(output_inbox=str(tmp_path / "inbox"), output_inputs=str(tmp_path / "inputs"))
    saved = {**_company(_histories()), "data_source": "Yahoo", "_cached_epoch": 1.0}
    scraper._cache_path_for("MADE").write_text(json.dumps(saved), encoding="utf-8")
    loaded = scraper._load_cached_company("MADE", max_age_hours=0)
    assert loaded["historicals"]["payables"] == SUPPLIER_BILLS
    assert loaded["historicals"]["other_liabilities"][-1] == pytest.approx(18.178)
