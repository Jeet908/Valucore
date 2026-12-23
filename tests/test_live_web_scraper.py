import sys
from types import SimpleNamespace

import pandas as pd
import pytest

from src.ingestion.live_web_scraper import FinancialCompany, LiveWebScraper, SpendingNotReported
from financial_engine.core.config import ModelConfiguration
from financial_engine.engine import FinancialEngine
from financial_engine.reporting.html_dashboard import HTMLDashboardGenerator


def _fake_ticker():
    periods = pd.to_datetime(["2021-12-31", "2022-12-31", "2023-12-31", "2024-12-31"])
    income = pd.DataFrame(
        [
            [500e6, 550e6, 600e6, 650e6],
            [100e6, 110e6, 120e6, 130e6],
            [10e6, 11e6, 12e6, 13e6],
            [5e6, 5e6, 5e6, 5e6],
            [20e6, 22e6, 24e6, 26e6],
            [365e6, 402e6, 439e6, 476e6],
        ],
        index=[
            "Total Revenue",
            "Cost Of Revenue",
            "Depreciation And Amortization In Income Statement",
            "Interest Expense",
            "Tax Provision",
            "Net Income Common Stockholders",
        ],
        columns=periods,
    )
    balance = pd.DataFrame(
        [
            [1e9, 1.1e9, 1.2e9, 1.3e9],
            [300e6, 330e6, 360e6, 390e6],
            [700e6, 770e6, 840e6, 910e6],
            [100e6, 110e6, 120e6, 130e6],
            [100e6, 110e6, 120e6, 130e6],
            [100e6, 110e6, 120e6, 130e6],
            [700e6, 770e6, 840e6, 910e6],
            [50e6, 55e6, 60e6, 65e6],
            [40e6, 44e6, 48e6, 52e6],
            [10e6, 10e6, 10e6, 10e6],
            [690e6, 760e6, 830e6, 900e6],
        ],
        index=[
            "Total Assets",
            "Total Liabilities Net Minority Interest",
            "Total Equity Gross Minority Interest",
            "Cash And Cash Equivalents",
            "Accounts Receivable",
            "Inventory",
            "Net PPE",
            "Total Debt",
            "Accounts Payable",
            "Common Stock",
            "Retained Earnings",
        ],
        columns=periods,
    )
    cashflow = pd.DataFrame(
        [
            [350e6, 380e6, 410e6, 440e6],
            [-100e6, -110e6, -120e6, -130e6],
            [-200e6, -220e6, -240e6, -260e6],
            [-10e6, -11e6, -12e6, -13e6],
            [-20e6, -22e6, -24e6, -26e6],
        ],
        index=[
            "Operating Cash Flow",
            "Investing Cash Flow",
            "Financing Cash Flow",
            "Capital Expenditure",
            "Cash Dividends Paid",
        ],
        columns=periods,
    )
    return SimpleNamespace(
        info={
            "longName": "Live Example Corporation",
            "currency": "USD",
            "exchange": "NYQ",
            "industry": "Technology",
            "sector": "Technology",
            "currentPrice": 20.0,
            "sharesOutstanding": 1e9,
            "marketCap": 20e9,
            "beta": 1.1,
        },
        income_stmt=income,
        balance_sheet=balance,
        cashflow=cashflow,
    )


def test_extraction_uses_live_quote_and_common_annual_periods(monkeypatch):
    ticker = _fake_ticker()
    monkeypatch.setitem(
        sys.modules,
        "yfinance",
        SimpleNamespace(Ticker=lambda symbol: ticker),
    )
    candidate = {
        "ticker": "EXAMPLE",
        "name": "Example Corporation",
        "industry": "Technology",
        "beta": 1.0,
    }

    company = LiveWebScraper._extract_live_company(candidate)
    config = LiveWebScraper()._build_engine_config(company)

    assert company["name"] == "Live Example Corporation"
    assert company["current_market_price"] == 20.0
    assert company["shares_outstanding"] == 1.0
    assert company["market_cap"] == 20.0
    assert company["years"] == ["FY21A", "FY22A", "FY23A", "FY24A"]
    assert company["historicals"]["revenue"] == [0.5, 0.55, 0.6, 0.65]
    assert company["historicals"]["operating_cash_flow"] == [0.35, 0.38, 0.41, 0.44]
    assert company["historicals"]["payables"] == [0.04, 0.044, 0.048, 0.052]
    assert company["historicals"]["other_liabilities"] == pytest.approx([0.21, 0.231, 0.252, 0.273])
    assert config["valuation_inputs"]["current_market_price"] == 20.0
    assert config["historicals"]["net_fixed_assets"][-1] == pytest.approx(0.91)
    model = FinancialEngine(ModelConfiguration.from_dict(config)).solve(run_mc=True, mc_iterations=20)
    assert model.audit_certificate.is_valid
    assert all(check.max_discrepancy == 0.0 for check in model.audit_certificate.checks)
    dashboard = HTMLDashboardGenerator(model).render()
    assert 'aria-label="Monte Carlo distribution of simulated share prices"' in dashboard
    assert "Monte Carlo Price Distribution (20 simulations)" in dashboard
    assert dashboard.count("<rect") == 25


def test_extraction_rejects_fewer_than_four_common_statement_years(monkeypatch):
    ticker = _fake_ticker()
    ticker.income_stmt = ticker.income_stmt.iloc[:, -3:]
    monkeypatch.setitem(
        sys.modules,
        "yfinance",
        SimpleNamespace(Ticker=lambda symbol: ticker),
    )

    with pytest.raises(ValueError, match="at least 4"):
        LiveWebScraper._extract_live_company({"ticker": "EXAMPLE"})


def _read(monkeypatch, income_rows=None, balance_rows=None, cash_rows=None, drop=()):
    ticker = _fake_ticker()
    for name, rows in (("income_stmt", income_rows), ("balance_sheet", balance_rows), ("cashflow", cash_rows)):
        frame = getattr(ticker, name).drop(index=list(drop), errors="ignore")
        for label, values in (rows or {}).items():
            frame.loc[label] = values
        setattr(ticker, name, frame)
    monkeypatch.setitem(sys.modules, "yfinance", SimpleNamespace(Ticker=lambda symbol: ticker))
    return LiveWebScraper._extract_live_company({"ticker": "EXAMPLE", "name": "Example", "industry": "Technology"})


@pytest.mark.parametrize("row", [None, [float("nan"), 1e9, 1e9, 1e9], [1e9, float("nan"), 1e9, 1e9]])
def test_spending_that_is_not_reported_is_never_taken_as_zero(monkeypatch, row):
    """Banks, insurers and property companies often leave the row out."""
    changes = {"drop": ("Capital Expenditure",)} if row is None else {"cash_rows": {"Capital Expenditure": row}}
    with pytest.raises(SpendingNotReported):
        _read(monkeypatch, **changes)


def test_cash_flow_that_is_not_reported_is_left_blank(monkeypatch):
    """The reports would print a zero as a real figure."""
    history = _read(monkeypatch, drop=("Operating Cash Flow",),
                    cash_rows={"Financing Cash Flow": [float("nan"), -220e6, -240e6, -260e6]})["historicals"]
    assert history["operating_cash_flow"] == [None] * 4
    assert history["financing_cash_flow"] == [None, -0.22, -0.24, -0.26]
    assert history["investing_cash_flow"] == [-0.1, -0.11, -0.12, -0.13]


def _read_five_years(monkeypatch, unreported, frame="cashflow", row="Capital Expenditure", income_rows=None):
    """Five years listed, one of them (0 is the oldest) without the given row."""
    ticker = _fake_ticker()
    for label, values in (income_rows or {}).items():
        ticker.income_stmt.loc[label] = values
    for name in ("income_stmt", "balance_sheet", "cashflow"):
        rows = getattr(ticker, name)
        oldest = min(rows.columns)
        setattr(ticker, name, rows.assign(**{"blank": rows[oldest]}).rename(columns={"blank": oldest - pd.DateOffset(years=1)}))
    changed = getattr(ticker, frame)
    changed.loc[row, sorted(changed.columns)[unreported]] = float("nan")
    monkeypatch.setitem(sys.modules, "yfinance", SimpleNamespace(Ticker=lambda symbol: ticker))
    return LiveWebScraper._extract_live_company({"ticker": "EXAMPLE", "name": "Example", "industry": "Technology"})


def test_an_oldest_year_without_spending_is_left_out(monkeypatch):
    company = _read_five_years(monkeypatch, unreported=0)
    assert len(company["years"]) == 4 and all(company["historicals"]["capex"])


@pytest.mark.parametrize("unreported", [2, 4])
def test_a_later_year_without_spending_is_not_skipped_over(monkeypatch, unreported):
    with pytest.raises(SpendingNotReported):
        _read_five_years(monkeypatch, unreported)


def test_accounts_laid_out_like_a_banks_are_refused(monkeypatch):
    """Banks, lenders and insurers report no operating profit, cost of sales or current assets."""
    with pytest.raises(FinancialCompany):
        _read(monkeypatch, drop=("Cost Of Revenue",))


@pytest.mark.parametrize("rows", [
    {"income_rows": {"Operating Income": [300e6] * 4}},
    {"balance_rows": {"Current Assets": [300e6] * 4}},
])
def test_any_line_of_an_ordinary_company_is_enough(monkeypatch, rows):
    """Booking reports no cost of sales, but is no lender."""
    assert _read(monkeypatch, drop=("Cost Of Revenue",), **rows)["years"]


TOTALS = [500e6, 550e6, 600e6, 650e6]
PROFIT_AND_COSTS = {"Operating Income": [380e6, 418e6, 456e6, 494e6], "Total Expenses": [120e6, 132e6, 144e6, 156e6]}
BEFORE_REBATES = {"Operating Revenue": [1100e6, 1210e6, 1320e6, 1430e6]}


def test_sales_before_rebates_are_never_taken_as_total_sales(monkeypatch):
    """Visa, Philip Morris and Novo Nordisk publish an operating revenue far above their sales."""
    with pytest.raises(ValueError):
        _read(monkeypatch, income_rows=BEFORE_REBATES, drop=("Total Revenue",))


def test_total_sales_not_given_are_worked_out_and_disclosed(monkeypatch):
    given = _read(monkeypatch, income_rows={**BEFORE_REBATES, **PROFIT_AND_COSTS})
    worked_out = _read(monkeypatch, income_rows={**BEFORE_REBATES, **PROFIT_AND_COSTS}, drop=("Total Revenue",))
    assert worked_out["historicals"] == given["historicals"]
    assert given["sales_source"] is None and "operating profit plus operating costs" in worked_out["sales_source"]


def test_total_sales_as_given_win_over_the_worked_out_figure(monkeypatch):
    """Other income is in the total a company reports, but not in its operating profit."""
    less = {**PROFIT_AND_COSTS, "Operating Income": [v - 20e6 for v in PROFIT_AND_COSTS["Operating Income"]]}
    company = _read(monkeypatch, income_rows=less)
    assert company["historicals"]["revenue"] == [v / 1e9 for v in TOTALS]


def test_one_year_without_total_sales_does_not_mix_two_measures(monkeypatch):
    """A change of measure between years would look like growth."""
    less = {**PROFIT_AND_COSTS, "Operating Income": [v - 20e6 for v in PROFIT_AND_COSTS["Operating Income"]]}
    company = _read(monkeypatch, income_rows={**less, "Total Revenue": TOTALS[:3] + [None]})
    assert company["historicals"]["revenue"] == pytest.approx([v / 1e9 - 0.02 for v in TOTALS])


@pytest.mark.parametrize("missing", [2, 4])
def test_a_later_year_without_total_sales_is_not_skipped_over(monkeypatch, missing):
    with pytest.raises(ValueError, match="sales, assets or equity"):
        _read_five_years(monkeypatch, missing, frame="income_stmt", row="Total Revenue")


@pytest.mark.parametrize("income_rows", [None, {"Operating Income": [360e6] * 4, "Total Expenses": [120e6] * 4}])
def test_an_oldest_year_without_total_sales_is_left_out(monkeypatch, income_rows):
    """The four years that are used have a reported total, so nothing is worked out."""
    company = _read_five_years(monkeypatch, 0, frame="income_stmt", row="Total Revenue", income_rows=income_rows)
    assert company["historicals"]["revenue"] == [v / 1e9 for v in TOTALS] and company["sales_source"] is None


INCOME_ROW = "Depreciation And Amortization In Income Statement"
FULL, IN_COSTS = [40e6, 44e6, 48e6, 52e6], [0.04, 0.044, 0.048, 0.052]


@pytest.mark.parametrize("rows", [
    {"income_rows": {"Reconciled Depreciation": FULL}},
    {"cash_rows": {"Depreciation And Amortization": FULL}},
])
def test_depreciation_counted_in_cost_of_sales_is_not_missed(monkeypatch, rows):
    """The income statement's own row often leaves out most of it."""
    part, full = _read(monkeypatch), _read(monkeypatch, **rows)
    assert part["historicals"]["depreciation"] == [0.01, 0.011, 0.012, 0.013]
    assert full["historicals"]["depreciation"] == IN_COSTS
    profit = [[h["revenue"][i] - h["cogs"][i] - h["other_expenses"][i] - h["depreciation"][i] for i in range(4)]
              for h in (part["historicals"], full["historicals"])]
    assert profit[0] == pytest.approx(profit[1]), "operating profit is as reported either way"


PPE = {"Net PPE": [300e6, 320e6, 350e6, 400e6]}
GOODWILL, BOTH = {"Goodwill": [200e6] * 4}, {"Goodwill And Other Intangible Assets": [280e6, 270e6, 260e6, 250e6]}


@pytest.mark.parametrize("rows, patents", [
    ({**GOODWILL, **BOTH, "Other Intangible Assets": [90e6] * 4}, [0.09] * 4),
    ({**GOODWILL, **BOTH}, [0.08, 0.07, 0.06, 0.05]),
    (BOTH, [0.0] * 4),  # nothing says how much of the total is goodwill
    ({}, [0.0] * 4),
])
def test_patents_wear_out_and_goodwill_does_not(monkeypatch, rows, patents):
    hist = _read(monkeypatch, balance_rows={**PPE, **rows})["historicals"]
    assert hist["reported_intangibles"] == pytest.approx(patents)
    assert hist["net_fixed_assets"] == pytest.approx([p / 1e9 + i for p, i in zip(PPE["Net PPE"], patents)])
    owned = zip(*(hist[k] for k in ("cash", "receivables", "inventory", "net_fixed_assets", "other_assets")))
    assert [sum(year) for year in owned] == pytest.approx(hist["total_assets"])
