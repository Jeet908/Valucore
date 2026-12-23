"""Banks are valued on reported accounts, or refused, and every file states the same value."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import openpyxl
import pandas as pd
import pytest

from financial_engine.core.config import ModelConfiguration
from financial_engine.engine import FinancialEngine
from financial_engine.reporting.bank_report import review_bank
from financial_engine.valuation import bank_model
from src.datalake.catalog_store import institutional_catalog
from src.datalake.hydrator import EntityHydrator
from src.ingestion.bank_accounts import BankAccountsUnavailable, read_bank_accounts
from src.ingestion.live_web_scraper import LiveDataUnavailable, LiveWebScraper

BANK_ACCOUNTS = json.loads((Path(__file__).parent / "fixtures" / "bank_accounts.json").read_text(encoding="utf-8"))
PROFIT, DIVIDENDS, EQUITY = BANK_ACCOUNTS["profit"], BANK_ACCOUNTS["dividends"], BANK_ACCOUNTS["equity"]


def _company(**changes):
    return {**EntityHydrator()._hydrate_bank(institutional_catalog.get("US:JPM"))[0], **changes}


def _solve(company, rates=(0.042, 0.048, 0.025)):
    config = ModelConfiguration.from_dict(json.loads(json.dumps(bank_model.build_bank_config(company, *rates))))
    return FinancialEngine(config).solve(mc_iterations=200)


def _statements(days=("2025-12-31", "2024-12-31", "2023-12-31", "2022-12-31"), drop=(), revenue_line="Operating Revenue"):
    def frame(rows):
        return pd.DataFrame({k: v[: len(days)] for k, v in rows.items() if k not in drop},
                            index=pd.to_datetime(list(days))).T

    return SimpleNamespace(
        income_stmt=frame({
            revenue_line: [50e9, 46e9, 43e9, 40e9], "Tax Provision": [4e9, 3.75e9, 3.5e9, 3e9],
            "Net Income Common Stockholders": [13.8e9, 13e9, 12.3e9, 11e9],
        }),
        balance_sheet=frame({"Common Stock Equity": [118e9, 111e9, 105e9, 100e9], "Total Assets": [1.5e12] * 4}),
        cashflow=frame({"Cash Dividends Paid": [-6.5e9, -6e9, -5.5e9, -5e9]}),
    )


# ── Reading the accounts ─────────────────────────────────────────────────────

def test_accounts_are_read_oldest_first_in_the_requested_unit():
    accounts = read_bank_accounts(_statements(), 1e9)
    for key in ("years", "revenue", "tax", "profit", "equity", "dividends"):
        assert accounts[key] == BANK_ACCOUNTS[key]
    assert accounts["year_end"] == "2025-12-31" and accounts["dividends_reported"]


@pytest.mark.parametrize("line", ["Operating Revenue", "Tax Provision", "Net Income Common Stockholders",
                                  "Common Stock Equity"])
def test_a_missing_line_refuses_the_bank(line):
    """Without either income line, that is: see the next test for one of the two."""
    with pytest.raises(BankAccountsUnavailable):
        read_bank_accounts(_statements(drop=(line,)), 1e9)


def test_a_bank_without_its_total_income_says_so(monkeypatch):
    """The value does not use income, but the report prints it."""
    total, operating = (read_bank_accounts(_statements(revenue_line=line), 1e9)
                        for line in ("Total Revenue", "Operating Revenue"))
    sources = []
    for accounts in (total, operating):
        monkeypatch.setattr(EntityHydrator, "_fetch_bank_accounts", staticmethod(lambda ticker, scale, found=accounts: found))
        sources.append(_company()["data_source"])
    assert ["operating revenue is shown" in source for source in sources] == [False, True]


def test_a_gap_between_years_is_not_bridged():
    with pytest.raises(BankAccountsUnavailable):
        read_bank_accounts(_statements(days=("2026-09-30", "2024-09-30", "2023-09-30", "2022-09-30")), 1e9)


def test_missing_dividends_are_reported_as_missing(monkeypatch):
    accounts = read_bank_accounts(_statements(drop=("Cash Dividends Paid",)), 1e9)
    assert accounts["dividends"] == [0.0] * 4 and not accounts["dividends_reported"]
    monkeypatch.setattr(EntityHydrator, "_fetch_bank_accounts", staticmethod(lambda ticker, scale: accounts))
    assert "Dividends are not reported" in _company()["data_source"]


def test_a_bank_without_accounts_is_refused(monkeypatch):
    def missing(ticker, scale):
        raise BankAccountsUnavailable("only 1 complete years")

    monkeypatch.setattr(EntityHydrator, "_fetch_bank_accounts", staticmethod(missing))
    with pytest.raises(LiveDataUnavailable):
        _company()


@pytest.mark.parametrize("quote", [{"financialCurrency": "EUR"}, {"statement_currency_missing": True}])
def test_a_bank_with_accounts_in_an_unexpected_currency_is_refused(monkeypatch, quote):
    monkeypatch.setattr(EntityHydrator, "_fetch_quote_info", staticmethod(
        lambda ticker: {"currentPrice": 40.0, "sharesOutstanding": 5e9, **quote}))
    with pytest.raises(LiveDataUnavailable):
        _company()


# ── The valuation ────────────────────────────────────────────────────────────

def test_engine_value_equals_residual_income_and_balances():
    model = _solve(_company())
    dcf, forecast = model.dcf_result, bank_model.bank_forecast_of(model)
    expected = bank_model.residual_income_value(forecast, dcf.wacc, dcf.terminal_growth_rate)
    assert dcf.equity_value == pytest.approx(expected, abs=1e-9)
    assert max(c.max_discrepancy for c in model.audit_certificate.checks) < 1e-9
    assert model.income_statement.pat[:4] == pytest.approx(PROFIT)
    assert model.income_statement.pat[4:] == pytest.approx(forecast.profit)
    assert model.balance_sheet.total_assets[4:] == pytest.approx(forecast.closing_equity)


def test_faster_growth_costs_a_bank_the_equity_it_needs():
    """Across the whole table, growth is paid for with retained profit, as in the bank formula."""
    model = _solve(_company())
    forecast, table = bank_model.bank_forecast_of(model), model.sensitivity
    for rate, row in zip(table.row_values, table.matrix):
        expected = [bank_model.residual_income_value(forecast, rate, growth) / model.dcf_result.shares_outstanding
                    for growth in table.col_values]
        assert row == pytest.approx(expected, rel=0.02)


def test_a_bank_earning_exactly_its_cost_of_equity_is_worth_book():
    rate = bank_model.average_roe(PROFIT, EQUITY)
    forecast = bank_model.forecast_bank(PROFIT, DIVIDENDS, EQUITY, rate, 0.025)
    assert bank_model.residual_income_value(forecast, rate, 0.025) == pytest.approx(EQUITY[-1])


@pytest.mark.parametrize("beta", [1.0, 2.5])  # earning above, then below, the cost of equity
def test_range_surrounds_the_main_value(beta):
    values = bank_model.bank_value_range(_solve(_company(beta=beta)))
    assert values.low < values.base < values.high
    assert values.long_run_roe == pytest.approx((values.average_roe + values.cost_of_equity) / 2)


def test_growth_ignores_a_merger_and_buybacks():
    kept = bank_model.starting_growth([10, 10, 10, 10], [5, 5, 5, 5], [100, 105, 190, 195])
    assert kept < 0.06
    assert bank_model.starting_growth([10, 10, 10, 10], [2, 2, 2, 2], [100, 99, 98, 97]) == 0.0


@pytest.mark.parametrize("profit, equity", [([-5.0] * 4, EQUITY), (PROFIT, [100.0, -5.0, 111.0, 118.0]), (PROFIT[:2], EQUITY[:2])])
def test_a_bank_the_method_cannot_value_is_refused(profit, equity):
    with pytest.raises(bank_model.BankValueUndefined):
        bank_model.forecast_bank(profit, [0.0] * len(profit), equity, 0.09, 0.025)


def test_review_flags_a_very_low_cost_of_equity():
    codes = {a["code"] for a in review_bank(_solve(_company(beta=0.45), (0.021, 0.062, 0.032)))["anomalies"]}
    assert "BANK_LOW_COST_OF_EQUITY" in codes


# ── The files ────────────────────────────────────────────────────────────────

def test_website_and_every_file_state_one_value(tmp_path):
    from pptx import Presentation

    from src.portal.database import Job, SessionLocal
    from tests.test_live_data_fallback import _run_job

    assert _run_job(tmp_path, entity_id="US:JPM")[:2] == ("succeeded", None)
    with SessionLocal() as db:
        job = db.query(Job).filter_by(workspace_path=str(tmp_path)).one()
        result = job.result_json if isinstance(job.result_json, dict) else json.loads(job.result_json)
    company, bank, files = result["company"], result["bank_valuation"], result["_private_files"]
    assert company["fair_value_per_share"] == bank["value_per_share"]
    assert company["enterprise_value"] == company["equity_value"]
    assert result["pain_points"] is None and result["dupont_roe"] is None
    assert result["sensitivity"]["matrix"][2][2] == bank["value_per_share"]
    sent = result["sensitivity"]  # what the page's interactive table recalculates from
    rate, growth, payouts = sent["center_wacc"], sent["center_growth"], sent["fcff_list"]
    value = sum(x / (1 + rate) ** t for t, x in enumerate(payouts, start=1))
    value += payouts[-1] * (1 + growth) / (rate - growth) / (1 + rate) ** len(payouts)
    assert round(value / sent["shares_outstanding"], 2) == bank["value_per_share"]
    assert result["audit_annexure"]["source_label"].startswith("Yahoo Finance annual accounts to 2025-12-31")

    shapes = [s for slide in Presentation(files["pptx_pitchbook"]).slides for s in slide.shapes]
    slides = " ".join(cell.text for s in shapes if s.has_table for cell in s.table.iter_cells())
    page, memo = (open(files[k], encoding="utf-8").read() for k in ("dashboard_html", "investment_memo_md"))
    for text in (slides, page, memo):
        for figure in ("value_per_share", "low_value_per_share", "high_value_per_share"):
            assert f"{bank[figure]:,.2f}" in text
        assert not any(word in text for word in ("EBITDA", "WACC", "LBO", "Inventory", "COGS"))
    output = json.loads(open(files["valuation_output_json"], encoding="utf-8").read())
    assert output["lbo"] is None and output["comps"] is None
    assert round(output["valuation"]["fair_value_per_share"], 2) == bank["value_per_share"]

    for key in ("xlsx_model", "engine_model_xlsx"):
        book = openpyxl.load_workbook(files[key])
        assert book.sheetnames == ["Summary", "Inputs", "Accounts", "Valuation", "Range", "Sensitivity"]
        assert "JPMorgan" in book["Summary"]["A1"].value and book["Summary"]["B4"].value.startswith("=Valuation!")
        assert [book["Accounts"].cell(10, c).value for c in range(2, 6)] == EQUITY


def test_company_diagnostics_decline_a_bank():
    from fastapi import HTTPException

    from src.portal.diagnostics_routes import _refuse_bank

    with pytest.raises(HTTPException) as refused:
        _refuse_bank(_solve(_company()).config)
    assert refused.value.status_code == 422


def test_a_loss_making_bank_issues_no_report_and_is_not_charged(monkeypatch, tmp_path):
    from tests.test_live_data_fallback import _run_job

    losses = {**BANK_ACCOUNTS, "profit": [-3.0] * 4}
    monkeypatch.setattr(EntityHydrator, "_fetch_bank_accounts", staticmethod(lambda ticker, scale: losses))
    assert _run_job(tmp_path, entity_id="US:JPM") == ("failed", "no_positive_value", 0, 0)


def test_word_report_describes_the_bank_method():
    import io

    from docx import Document

    from src.portal.word_report import build_word_report

    model = _solve(_company())
    bank = bank_model.bank_summary(model)
    company = {"name": "A Bank", "currency": "USD", "wacc": 9.24, "equity_value": bank["implied_equity_value"],
               "enterprise_value": bank["implied_equity_value"], "fair_value_per_share": bank["value_per_share"]}
    doc = Document(io.BytesIO(build_word_report({"company": company, "bank_valuation": bank})))
    text = " ".join([p.text for p in doc.paragraphs] + [c.text for t in doc.tables for r in t.rows for c in r.cells])
    assert "residual income" in text and "Range per share" in text
    assert "WACC" not in text and "Enterprise value" not in text
