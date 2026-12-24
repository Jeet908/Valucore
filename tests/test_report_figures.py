"""The reports show the years, cash flow and margins of the company's own accounts, and no praise nobody checked."""
from __future__ import annotations

import dataclasses
import json
import math
import re
import types
from pathlib import Path

import openpyxl
import pytest
from pptx import Presentation

from discover_and_run import run_discovery_pipeline
from financial_engine.reporting.html_dashboard import HTMLDashboardGenerator
from financial_engine.reporting.quant_agents import generate_ic_thesis
from src.exporters import executive_pack
from src.exporters.executive_pack import ExecutivePackCompiler, _fmt_pct, _kpi_rows
from src.exporters.past_results import cash_text, margin_text
from src.exporters.tabs.cells import amounts_in
from src.ingestion.live_web_scraper import LiveWebScraper, split_filing
from src.ingestion.market_universe import MarketUniverseManager
from tests.test_live_data_fallback import _real
from tests.test_upload_results import _accounts, _upload, _upload_csv

REPORTED, FORECAST = ["FY23A", "FY24A", "FY25A", "FY26A"], ["FY27E", "FY28E", "FY29E", "FY30E", "FY31E"]
CASH_LINES = {"operating_cash_flow": 9, "investing_cash_flow": 13, "financing_cash_flow": 18}  # rows of the Excel page


@pytest.fixture(scope="module")
def listed(tmp_path_factory):
    """Reports for a real company, its accounts moved on a year so that they end in FY26."""
    company = {**_real(), "historicals": split_filing(_real()["historicals"]), "years": REPORTED}
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(LiveWebScraper, "_extract_live_company", staticmethod(lambda candidate: json.loads(json.dumps(company))))
        patch.setattr(MarketUniverseManager, "sync_in_background", lambda self: False)
        return run_discovery_pipeline(ticker="MCD", mc_iterations=100, quiet=True, workspace_root=tmp_path_factory.mktemp("mcd"))


@pytest.fixture(scope="module")
def partnership(tmp_path_factory):
    """Reports for a firm that publishes its sales but no accounts."""
    return run_discovery_pipeline(entity_id="ADV:DELOITTE", mc_iterations=100, quiet=True,
                                  workspace_root=tmp_path_factory.mktemp("deloitte"))


@pytest.fixture(scope="module")
def upload(tmp_path_factory):
    """Reports for an uploaded file whose latest year comes first, with a cash flow line of its own."""
    accounts = {**_accounts(), "cfo": [130.0, 151.0, 178.0]}
    turned = {key: line[::-1] if isinstance(line, list) else line for key, line in accounts.items()}
    result = _upload(tmp_path_factory.mktemp("upload"), {**turned, "periods": ["2024-25", "2023-24", "2022-23"]})
    return {"result": result, "files": result["_private_files"], "accounts": accounts}


def _slides(path: str) -> list:
    return list(Presentation(path).slides)


def _table(path: str, corner: str) -> dict[str, list[str]]:
    """The slide table whose first heading is `corner`, as {line: cells}."""
    for slide in _slides(path):
        for shape in slide.shapes:
            if shape.has_table and shape.table.cell(0, 0).text == corner:
                return {row.cells[0].text: [cell.text for cell in row.cells][1:] for row in shape.table.rows}
    raise AssertionError(f"no table headed {corner!r}")


def _text(slide) -> str:
    return " ".join(shape.text_frame.text for shape in slide.shapes if shape.has_text_frame)


def _shown(values: list) -> list[str]:
    """Figures the way the slides print them."""
    return ["—" if v is None else f"({-v:,.1f})" if round(v, 9) < 0 else f"{v:,.1f}" for v in values]


def _less(cash: list, spending: list) -> list:
    return [None if c is None or s is None else c - s for c, s in zip(cash, spending)]


def _headings(path: str, sheet: str, row: int, first: int = 2) -> list[str]:
    page = openpyxl.load_workbook(path)[sheet]
    return [page.cell(row, c).value for c in range(first, page.max_column + 1) if page.cell(row, c).value]


# ── Years ────────────────────────────────────────────────────────────────────

def test_no_year_is_shown_both_as_reported_and_as_forecast(listed):
    files = listed["paths"]
    assert _table(files["pack_pptx"], "Line Item")["Line Item"] == REPORTED + FORECAST
    assert _table(files["pack_pptx"], "Financial Metric")["Financial Metric"] == REPORTED
    for sheet in ("03_Income_Statement", "04_Balance_Sheet", "05_Cash_Flow"):
        assert _headings(files["pack_xlsx"], sheet, 3) == REPORTED + FORECAST
    page = Path(files["dashboard_html"]).read_text(encoding="utf-8")
    assert "Total Debt (FY26)" in page and "Cash & Cash Eq. (FY26)" in page and "FY26E" not in page


def test_an_upload_is_shown_in_time_order_under_its_own_headings(upload):
    table = _table(upload["files"]["pptx_pitchbook"], "Line Item")
    assert table["Line Item"] == ["2022-23", "2023-24", "2024-25", "FY26E", "FY27E", "FY28E", "FY29E", "FY30E"]
    assert table["Revenue"][:3] == _shown(upload["accounts"]["revenue"])
    assert upload["result"]["dupont_roe"]["years"] == table["Line Item"][3:], "the page counts on from the same year"


def test_an_upload_is_worth_the_same_whichever_year_comes_first(upload, tmp_path):
    oldest_first = _upload(tmp_path, {**upload["accounts"], "periods": ["2022-23", "2023-24", "2024-25"]})
    assert oldest_first["company"]["fair_value_per_share"] == upload["result"]["company"]["fair_value_per_share"]
    assert oldest_first["model_notes"] == upload["result"]["model_notes"]


def test_an_upload_without_named_years_says_how_they_are_counted(tmp_path):
    result = _upload_csv(tmp_path, "Particulars (in crores),Previous Year,Current Year")
    assert any("does not name its years" in note for note in result["model_notes"])
    table = _table(result["_private_files"]["pptx_pitchbook"], "Line Item")
    assert table["Line Item"][:4] == ["Previous Year", "Current Year", "Year +1E", "Year +2E"]


def _revenue_bars(patch: pytest.MonkeyPatch, revenue: dict) -> dict:
    """How the PDF's chart draws two past years and a forecast, as {"height": [...], "color": [...]}."""
    drawn, years = {}, list(revenue)
    patch.setattr(executive_pack.plt.Axes, "bar", lambda self, x, height, **style: drawn.update(style, height=list(height)))
    fin = {"hist_periods": years[:2], "revenue": revenue, "ebitda": dict.fromkeys(years, 2.0)}
    Path(ExecutivePackCompiler()._generate_trajectory_chart(fin, years, {})).unlink()
    return drawn


def test_the_chart_colours_past_years_by_the_accounts_and_not_by_the_heading(monkeypatch):
    past, latest, forecast = _revenue_bars(monkeypatch, {"2023-24": 9.0, "2024-25": 10.0, "FY26E": 11.0})["color"]
    assert past == latest != forecast


def test_the_chart_leaves_a_gap_for_a_figure_that_is_not_given(monkeypatch):
    missing, *given = _revenue_bars(monkeypatch, {"FY24": None, "FY25": 10.0, "FY26E": 11.0})["height"]
    assert math.isnan(missing) and given == [10.0, 11.0]


def test_the_currency_is_named_once(listed):
    assert amounts_in({"currency": "INR", "unit": "Crores"}) == "INR Crores"
    assert amounts_in({"currency": "INR", "unit": "Full amounts"}) == "INR"
    assert openpyxl.load_workbook(listed["paths"]["pack_xlsx"]).worksheets[0]["A3"].value == "Amounts in USD billion"
    assert "FY23A to FY26A, amounts in USD billion" in _text(_slides(listed["paths"]["pack_pptx"])[2])


def test_the_raw_data_page_lists_the_accounts_as_reported(listed):
    page = openpyxl.load_workbook(listed["paths"]["pack_xlsx"])["08_Raw_Data"]
    rows = {row[0]: list(row[1:5]) for row in page.iter_rows(min_row=4, values_only=True) if row[0]}
    reported = listed["company"]["historicals"]
    assert rows["Line Item"] == REPORTED
    assert rows["Revenue"] == reported["revenue"]
    assert rows["Unit"][0] == "USD billion" and not rows["Multiplier"][0], "nobody gave a multiplier"
    if "Ebitda" in rows:
        costs = zip(*(reported[key] for key in ("revenue", "cogs", "employee_costs", "other_expenses")))
        assert rows["Ebitda"] == pytest.approx([sales - sum(spent) for sales, *spent in costs])
    if "Pat" in rows:
        assert rows["Pat"] == pytest.approx(reported["reported_net_income"], rel=0.05)


# ── Cash flow and capital spending ───────────────────────────────────────────

def test_a_listed_companys_cash_flow_and_spending_are_shown(listed):
    reported, model = listed["company"]["historicals"], listed["engine_a_model"].cash_flow
    cash = [*reported["operating_cash_flow"], *model.operating_cash_flow]
    spending = [*reported["capex"], *map(abs, model.capex)]
    assert min(map(abs, cash + spending)) > 0
    table = _table(listed["paths"]["pack_pptx"], "Line Item")
    assert table["Operating Cash Flow"] == _shown(cash)
    assert table["CapEx"] == _shown(spending)
    assert table["Free Cash Flow"] == _shown(_less(cash, spending))
    past = _table(listed["paths"]["pack_pptx"], "Financial Metric")
    assert (past["Cash Flow from Ops"], past["Capital Expenditures"]) == (_shown(cash[:4]), _shown(spending[:4]))


def test_an_uploads_cash_flow_and_spending_are_shown(upload):
    table = _table(upload["files"]["pptx_pitchbook"], "Line Item")
    assert table["Operating Cash Flow"][:3] == _shown(upload["accounts"]["cfo"])
    assert table["CapEx"][:3] == _shown(upload["accounts"]["capex"])
    numbers = {line: [float(cell.replace(",", "").replace("(", "-").rstrip(")")) for cell in table[line]]
               for line in ("Revenue", "Operating Cash Flow", "CapEx", "Free Cash Flow")}
    assert min(numbers["CapEx"]) > 0
    for cash, spending, free in zip(*(numbers[line] for line in ("Operating Cash Flow", "CapEx", "Free Cash Flow"))):
        assert free == pytest.approx(cash - spending, abs=0.11)


def test_the_excel_cash_flow_page_shows_what_was_reported(listed):
    page = openpyxl.load_workbook(listed["paths"]["pack_xlsx"])["05_Cash_Flow"]
    reported = listed["company"]["historicals"]
    for line, row in CASH_LINES.items():
        assert [page.cell(row, c).value for c in range(2, 6)] == reported[line], line
    assert [page.cell(12, c).value for c in range(2, 6)] == [-spent for spent in reported["capex"]]


def test_a_firm_without_a_cash_flow_statement_is_not_given_one(partnership):
    table = _table(partnership["paths"]["pack_pptx"], "Line Item")
    past = len(partnership["company"]["years"])
    for line in ("Operating Cash Flow", "CapEx", "Free Cash Flow"):
        assert table[line][:past] == ["—"] * past, line
        assert "—" not in table[line][past:], line
    page = openpyxl.load_workbook(partnership["paths"]["pack_xlsx"])["05_Cash_Flow"]
    assert {page.cell(row, 2 + i).value for row in (*CASH_LINES.values(), 12) for i in range(past)} == {None}
    slide = _text(_slides(partnership["paths"]["pack_pptx"])[2])
    assert "No cash flow statement" in slide and not re.search(r"(?<![\d.,])0\.0", slide)


def test_an_upload_without_a_cash_flow_line_shows_none(tmp_path):
    table = _table(_upload(tmp_path, _accounts())["_private_files"]["pptx_pitchbook"], "Line Item")
    assert table["Operating Cash Flow"][:3] == table["Free Cash Flow"][:3] == ["—"] * 3
    assert table["CapEx"][:3] == _shown(_accounts()["capex"])


def _dashboard_rows(page: str) -> dict[str, list[str]]:
    """The dashboard's table rows, as {first cell: the other cells}."""
    rows = re.findall(r"<tr[^>]*><td>([^<]+)</td>(.*?)</tr>", page, re.S)
    return {name: re.findall(r"<td[^>]*>([^<]*)</td>", cells) for name, cells in rows}


def test_the_dashboard_shows_the_cash_flow_from_financing(listed):
    cash = listed["engine_a_model"].cash_flow
    financing = [repaid + paid for repaid, paid in zip(cash.debt_repayment, cash.dividends_paid)]
    assert cash.cash_from_financing == financing
    rows = _dashboard_rows(Path(listed["paths"]["dashboard_html"]).read_text(encoding="utf-8"))
    assert rows["Cash Flow from Financing (CFF)"] == [f"{amount:,.1f}" for amount in financing]


def test_the_dashboard_signs_a_release_of_working_capital_once(listed):
    model = listed["engine_a_model"]
    valued = dataclasses.replace(model.dcf_result, delta_nwc_deduction=[-14.7, 5.0, 0.0, -1.0, 1200.0])
    page = HTMLDashboardGenerator(dataclasses.replace(model, dcf_result=valued)).render()
    assert _dashboard_rows(page)["Less: Increase in NWC, net of Other Liabilities"] == ["+14.7", "-5.0", "-0.0", "+1.0", "-1,200.0"]


# ── What the slides say ──────────────────────────────────────────────────────

UNCHECKED = re.compile(r"audited|high quality|zero customer|superior|highly targeted|robust|cost discipline|stability|"
                       r"strengthens|resilience|normalized from|operating leverage modeled|margin expansion", re.IGNORECASE)


@pytest.mark.parametrize("company", ["listed", "partnership", "upload"])
def test_no_slide_praises_a_company_without_a_figure(company, request):
    built = request.getfixturevalue(company)
    path = built["files"]["pptx_pitchbook"] if company == "upload" else built["paths"]["pack_pptx"]
    for slide in _slides(path)[:7]:
        assert not UNCHECKED.search(_text(slide)), UNCHECKED.search(_text(slide))


def test_the_slide_gives_the_companys_own_margins_and_cash_flow(listed):
    reported = listed["company"]["historicals"]
    slide = " ".join(_text(_slides(listed["paths"]["pack_pptx"])[2]).split())
    gross = [(r - c) / r * 100 for r, c in zip(reported["revenue"], reported["cogs"])]
    assert f"Gross margin was {gross[0]:.1f}% in FY23A and {gross[-1]:.1f}% in FY26A" in slide
    assert f"Cash from operations was USD {sum(reported['operating_cash_flow']):,.1f} over FY23A to FY26A" in slide
    assert f"Capital spending was USD {sum(reported['capex']):,.1f}" in slide


def test_the_slide_says_that_a_partnerships_past_is_modelled(partnership):
    slide = _text(_slides(partnership["paths"]["pack_pptx"])[2])
    assert "modelled from it, not reported" in slide and "margin was" not in slide


def test_a_percentage_above_200_is_printed_in_full():
    assert (_fmt_pct(0.125), _fmt_pct(2.5), _fmt_pct(-3.0), _fmt_pct(None)) == ("12.5%", "250.0%", "-300.0%", "—")


def test_return_on_equity_needs_equity():
    fin = {"revenue": {"FY24": 0.0, "FY25": 50.0}, "gross_profit": {"FY25": 20.0}, "ebitda": {"FY25": 12.0}, "ebit": {"FY25": 10.0},
           "pat": {"FY25": 6.0}, "total_equity": {"FY24": 2.0, "FY25": -8.0}, "debt": {"FY25": 40.0}, "cash": {"FY25": 12.0}}
    rows = {name: cells for name, *cells in _kpi_rows(fin, ["FY24", "FY25"], tax_rate=0.2)}
    assert rows["ROE / ROCE %"] == ["—", "40.0%"], "negative equity: profit after tax on the 20 of capital employed"
    assert rows["YoY Growth %"] == ["—", "—"] and rows["Net Margin %"] == ["—", "12.0%"]


def test_the_pdf_gives_no_stand_in_for_a_startup_metric():
    drawn = []
    plain = types.SimpleNamespace(arr=12.0, burn_multiple=float("inf"))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(executive_pack, "Paragraph", lambda text, style: drawn.append(re.sub(r"<[^>]+>", "", text)) or text)
        ExecutivePackCompiler()._build_saas_pdf_table({"startup_metrics": plain}, *[None] * 3)
    values = drawn[4::3]
    assert values == ["12.00", *["—"] * 7]


def _by_year(*values, first=23):
    return {f"FY{first + i}A": value for i, value in enumerate(values)}


YEARS = ["FY23A", "FY24A", "FY25A"]


@pytest.mark.parametrize("sales, gross, ebitda, expected", [
    ((100, 110, 120), (40, 46, 54), (20, 21, 21.6),
     "Gross margin was 40.0% in FY23A and 45.0% in FY25A, up 5.0 points. "
     "EBITDA margin was 20.0% in FY23A and 18.0% in FY25A, down 2.0 points."),
    ((100, 110, 200), (40, 46, 80), (-10, 1, 10),
     "Gross margin was 40.0% in FY23A and 40.0% in FY25A, unchanged. "
     "EBITDA margin was -10.0% in FY23A and 5.0% in FY25A, up 15.0 points."),
    ((0, 0, 200), (0, 0, 80), (0, 0, 10), "Gross margin was 40.0% in FY25A. EBITDA margin was 5.0% in FY25A."),
    ((0, 0, 0), (0, 0, 0), (0, 0, 0), "No sales are given for past years."),
    ((100, 110, 120), (40, 46, 54), (None, 11, 18),
     "Gross margin was 40.0% in FY23A and 45.0% in FY25A, up 5.0 points. "
     "EBITDA margin was 10.0% in FY24A and 15.0% in FY25A, up 5.0 points."),
    ((100, 110, 120), (None, None, None), (None, None, None), "No profit figures are given for past years."),
])
def test_margins_are_described_by_their_own_figures(sales, gross, ebitda, expected):
    assert margin_text(YEARS, _by_year(*sales), _by_year(*gross), _by_year(*ebitda)) == expected


@pytest.mark.parametrize("cash, profit, spending, expected", [
    ((10, 20, 30), (20, 25, 30), (5, 5, 6.5),
     "Cash from operations was USD 60.0 over FY23A to FY25A, 80% of net income. Capital spending was USD 16.5, 5.0% of sales."),
    ((None, 20, 30), (20, 25, 30), (None, 5, 6),
     "Cash from operations was USD 50.0 over FY24A to FY25A, 91% of net income. Capital spending was USD 11.0, 4.8% of sales."),
    ((10, 20, 30), (20, 25, 30), (None, 5, 6),
     "Cash from operations was USD 60.0 over FY23A to FY25A, 80% of net income. "
     "Capital spending was USD 11.0 over FY24A to FY25A, 4.8% of sales."),
    ((10, 20, 30), (20, 25, 30), (None, None, None),
     "Cash from operations was USD 60.0 over FY23A to FY25A, 80% of net income. Capital spending is not given."),
    ((-5, -5, -2), (-20, 5, 5), (1, 1, 1),
     "Cash from operations was USD (12.0) over FY23A to FY25A, and net income was USD (10.0). "
     "Capital spending was USD 3.0, 0.9% of sales."),
    ((None, None, None), (20, 25, 30), (None, 5, 6),
     "No cash flow statement is given for past years. Capital spending was USD 11.0 over FY24A to FY25A, 4.8% of sales."),
    ((None, None, None), (20, 25, 30), (None, None, None),
     "No cash flow statement is given for past years. Capital spending is not given either."),
    ((None, None, 30), (20, 25, 30), (None, None, 6),
     "Cash from operations was USD 30.0 in FY25A, 100% of net income. Capital spending was USD 6.0, 5.0% of sales."),
])
def test_cash_flow_is_described_by_its_own_figures(cash, profit, spending, expected):
    sales = _by_year(100, 110, 120)
    assert cash_text(YEARS, _by_year(*cash), _by_year(*profit), _by_year(*spending), sales, "USD") == expected


def _highlights(net_debt: float, **metrics) -> str:
    base = {"wacc": 0.095, "income_statement": {"revenue": {"FY25A": 1000.0}, "ebitda": {"FY25A": 250.0}}}
    valued = {"enterprise_value": 5000.0, "price_per_share": 125.0, "net_debt": net_debt, "pv_ufcfs": [850.0], "pv_tv": 4150.0}
    pillars = generate_ic_thesis({"Base": base}, {"name": "Acme", "currency": "USD"}, valued, valued, valued, cagr=0.1, **metrics)
    assert len(pillars) == 4 and all(bullets for _, bullets, _ in pillars)
    return " ".join(bullet for _, bullets, _ in pillars for bullet in bullets)


def test_the_highlights_say_what_cash_and_debt_do_to_the_value():
    assert "Net cash of USD 200.0 is added to enterprise value to reach equity value." in _highlights(-200.0)
    assert "Net debt of USD 300.0 is deducted from enterprise value to reach equity value." in _highlights(300.0)


def test_a_highlight_without_a_figure_is_left_out():
    assert not UNCHECKED.search(_highlights(300.0))
    measured = _highlights(300.0, pain_points={"ccc": {"ccc_days": 40.0, "dso": 45.0, "dpo": 30.0}, "margin": {"sga_pct": 12.0}})
    assert "Cash Conversion Cycle is 40.0 days" in measured and "SG&A intensity tracks at 12.0% of revenue" in measured
