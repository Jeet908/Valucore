"""A figure the uploaded file leaves blank is shown as missing, never as zero, and never averaged as if it were zero."""
from __future__ import annotations

from pathlib import Path

import openpyxl
import pytest
from pptx import Presentation

from src.engine.drivers import DriverCalibrator
from src.engine.history import complete_history
from src.exporters.workbook_compiler import completed_accounts
from tests.excel_eval import Recalculated
from tests.upload_run import run_upload

YEARS = ("FY23", "FY24", "FY25")
FULL = {
    "Revenue from operations": (900, 1000, 1100), "Cost of materials consumed": (470, 520, 560),
    "Employee benefit expense": (140, 150, 160), "Other expenses": (95, 100, 110), "Depreciation": (28, 30, 32),
    "Finance costs": (11, 10, 9), "Tax expense": (40, 45, 55), "Cash": (60, 80, 95), "Trade receivables": (110, 120, 130),
    "Inventories": (55, 60, 65), "Property plant and equipment": (290, 300, 310), "Trade payables": (85, 90, 95),
    "Borrowings": (110, 100, 90), "Share capital": (100, 100, 100), "Retained earnings": (220, 270, 315),
}
SALES_ONLY_IN_THE_FIRST_YEAR = {k: v if k.startswith("Revenue") else (None, *v[1:]) for k, v in FULL.items()}
MISSING = "\u2014"


def _run(folder, lines: dict) -> dict:
    path = folder / "accounts.csv"
    rows = [",".join([name, *("" if v is None else str(v) for v in values)]) for name, values in lines.items()]
    path.write_text("\n".join([",".join(["Particulars (Rs in lakhs)", *YEARS]), *rows]) + "\n", encoding="utf-8")
    return run_upload(folder, path)[0]


def _without(*names: str) -> dict:
    return {name: values for name, values in FULL.items() if name not in names}


def _slides(result: dict) -> list:
    return list(Presentation(result["_private_files"]["pptx_pitchbook"]).slides)


def _table(result: dict, corner: str = "Line Item") -> dict[str, list[str]]:
    tables = [shape.table for slide in _slides(result) for shape in slide.shapes if shape.has_table]
    table = next(t for t in tables if t.cell(0, 0).text == corner)
    return {row.cells[0].text: [cell.text for cell in row.cells][1:] for row in table.rows}


def _memo(result: dict) -> str:
    return Path(result["_private_files"]["investment_memo_md"]).read_text(encoding="utf-8")


def _past_results(result: dict) -> str:
    return " ".join(" ".join(s.text_frame.text for s in _slides(result)[2].shapes if s.has_text_frame).split())


@pytest.fixture(scope="module")
def gaps(tmp_path_factory) -> dict:
    return _run(tmp_path_factory.mktemp("gaps"), SALES_ONLY_IN_THE_FIRST_YEAR)


# ── Lines worked out from the others ─────────────────────────────────────────

def _completed(**lines) -> dict:
    return complete_history({"revenue": [900, 1000, 1100], **lines})


def test_gross_profit_is_worked_out_only_where_the_cost_of_sales_is_given():
    assert _completed(cogs=[None, 520, 560])["gross_profit"] == [None, 480, 540]
    assert _completed(cogs=[470, 520, 560], gross_profit=[None, 481, None])["gross_profit"] == [430, 481, 540]


def test_a_firm_without_cost_of_sales_has_none_to_deduct():
    assert _completed()["gross_profit"] == [900, 1000, 1100]


def test_profit_after_tax_is_worked_out_from_the_lines_above_it():
    lines = {"ebitda": [195, 230, 270], "depreciation": [28, 30, 32], "tax": [40, 45, 55]}
    assert _completed(**lines, interest=[11, 10, 9], debt=[110, 100, 90])["pat"] == [116, 145, 174]
    assert _completed(**lines, interest=[None, 10, 9], debt=[110, 100, 90])["pat"] == [None, 145, 174]
    assert _completed(**lines)["pat"] == [127, 155, 183], "no debt, so no interest is missing"


@pytest.mark.parametrize("name", ["pat", "net_income", "reported_net_income"])
def test_a_reported_profit_after_tax_is_kept(name):
    assert _completed(**{name: [100, 110, None]}, pbt=[140, 150, 160], tax=[41, 41, 41])["pat"] == [100, 110, 119]


def test_the_average_gross_margin_leaves_out_a_year_without_cost_of_sales():
    drivers = DriverCalibrator().calibrate({"revenue": [900, 1000, 1100], "cogs": [None, 520, 560], "ebitda": [None, 230, 270]})
    assert drivers.avg_gross_margin == pytest.approx((480 + 540) / (1000 + 1100))


BALANCE_LINES = ["cash", "receivables", "inventory", "other_assets", "total_assets", "payables", "debt", "other_liabilities", "share_capital",
                 "retained_earnings", "total_equity", "total_liab_equity"]


@pytest.mark.parametrize("sales", [[0, 1000, 1100], [900, 1000, 1100]], ids=["empty year", "only the balance sheet is empty"])
@pytest.mark.parametrize("assets, total, spending", [
    ([0, 300, 320], [0, 800, 850], [None, None, 50]),
    ([300, 320, 0], [800, 850, 0], [None, 48, None]),
    ([300, 0, 320], [800, 0, 850], [None, None, None]),
    ([0, 0, 320], [0, 0, 850], [None, None, None]),
], ids=["first year", "last year", "middle year", "two years"])
def test_a_balance_sheet_of_zeros_does_not_show_what_the_company_owned(sales, assets, total, spending):
    """Some files fill a year they lack with zeros. The assets of the next year were not all bought in it."""
    completed = _completed(revenue=sales, net_fixed_assets=assets, total_assets=total, depreciation=[26, 28, 30], ebitda=[195, 230, 270])
    assert completed["capex"] == spending


@pytest.mark.parametrize("line", BALANCE_LINES)
def test_a_company_that_owned_no_fixed_assets_yet_did_buy_them(line):
    completed = _completed(net_fixed_assets=[0, 300, 320], depreciation=[0, 28, 30], ebitda=[195, 230, 270], **{line: [-5, 10, 10]})
    assert completed["capex"] == [None, 328, 50]


def test_reported_spending_is_kept_whatever_the_balance_sheet_shows():
    completed = _completed(net_fixed_assets=[0, 300, 320], total_assets=[0, 800, 850], depreciation=[0, 28, 30], capex=[0, 40, 41])
    assert completed["capex"] == [0, 40, 41]


def test_spending_listed_as_an_outflow_is_shown_as_spending():
    assert completed_accounts({"revenue": [900, 1000, 1100], "capex": [-40.0, -41.0, 42.0]})["capex"] == [40.0, 41.0, 42.0]


# ── What the reports print ───────────────────────────────────────────────────

def test_the_slides_show_a_blank_figure_as_missing(gaps):
    table = _table(gaps)
    assert table["Revenue"][:3] == ["900.0", "1,000.0", "1,100.0"]
    for line, given in {"Gross Profit": (480, 540), "EBITDA": (230, 270), "EBIT": (200, 238), "Net Income (PAT)": (145, 174),
                        "Total Assets": (560, 600), "Total Debt": (100, 90), "Cash & Equivalents": (80, 95)}.items():
        assert table[line][:3] == [MISSING, *(f"{value:,.1f}" for value in given)], line
    assert _table(gaps, "Financial Metric")["EBITDA"] == [MISSING, "230.0", "270.0"]


def test_the_slide_describes_only_the_years_with_figures(gaps):
    text = _past_results(gaps)
    assert "Gross margin was 48.0% in FY24 and 49.1% in FY25, up 1.1 points." in text
    assert "EBITDA margin was 23.0% in FY24 and 24.5% in FY25, up 1.5 points." in text
    assert "Capital spending was INR 42.0 in FY25, 3.8% of sales." in text


def test_the_memo_gives_the_latest_reported_year(gaps):
    memo = _memo(gaps)
    assert "- Revenue: INR 1,100.00\n" in memo and "- EBITDA: INR 270.00\n" in memo and "- Profit after tax: INR 174.00\n" in memo


def test_the_pdf_shows_a_blank_figure_as_missing(gaps):
    import fitz

    with fitz.open(gaps["_private_files"]["pdf_tearsheet"]) as pdf:
        words = "\n".join(page.get_text() for page in pdf).split("\n")
    for line, latest in {"Gross Margin %": "49.1%", "EBITDA Margin %": "24.5%", "Net Margin %": "15.8%", "ROE / ROCE %": "41.9%",
                         "Receivable Days (DSO)": "43", "Inventory Days (DIO)": "42", "Payable Days (DPO)": "62"}.items():
        first = words.index(line) + 1
        assert (words[first], words[first + 2]) == (MISSING, latest), line


def test_the_excel_pages_leave_a_blank_figure_blank(gaps):
    book = openpyxl.load_workbook(gaps["_private_files"]["xlsx_model"])
    income, balance, cash = (book[sheet] for sheet in ("03_Income_Statement", "04_Balance_Sheet", "05_Cash_Flow"))
    assert [income.cell(5, c).value for c in (2, 3, 4)] == [900, 1000, 1100]
    assert {income.cell(row, 2).value for row in range(6, 20)} == {None}
    assert {balance.cell(row, 2).value for row in range(5, 22)} == {None}
    assert {cash.cell(row, 2).value for row in range(5, 25)} == {None}
    for page in (balance, cash):  # Excel reads a blank as zero, which would show the check as passed
        assert not any("B" in str(rule.sqref) for rule in page.conditional_formatting)
    assert income["C18"].value == 145 and balance["C6"].value == 80


def test_a_firm_without_cost_of_sales_is_given_no_gross_margin(tmp_path):
    result = _run(tmp_path, _without("Cost of materials consumed", "Inventories"))
    table = _table(result)
    assert table["Gross Profit"][:3] == table["Revenue"][:3]
    assert "EBITDA margin was 73.9% in FY23 and 75.5% in FY25" in _past_results(result)
    sentences = [shape.text_frame.text for slide in _slides(result) for shape in slide.shapes if shape.has_text_frame]
    assert not any("Gross margin" in text for text in sentences)


def test_a_firm_without_debt_has_its_profit_and_tax_rate_measured(tmp_path):
    result = _run(tmp_path, _without("Finance costs", "Borrowings"))
    table = _table(result)
    assert table["Net Income (PAT)"][:3] == ["127.0", "155.0", "183.0"]
    assert table["Total Debt"][:3] == ["0.0", "0.0", "0.0"]
    assert not any("tax rate" in note for note in result["model_notes"])


def test_a_workbook_starts_from_the_last_reported_sales(tmp_path):
    """The valuation does, so the workbook's own formulas must too."""
    result = _run(tmp_path, {**FULL, "Revenue from operations": (900, 1000, None)})
    path = result["_private_files"]["xlsx_model"]
    assert Recalculated(path).value("07_DCF_&_Sensitivity", "B44") == pytest.approx(result["company"]["fair_value_per_share"], abs=0.01)
    book = openpyxl.load_workbook(path)
    latest, summary = book["03_Income_Statement"]["D5"], book.worksheets[0]
    assert latest.value == 1000 and "Not reported for this year" in latest.comment.text
    assert (summary["A6"].value, summary["B6"].value) == ("Revenue (Last Historical)", 1000)
    assert "- Revenue: not given\n" in _memo(result) and "- Profit after tax: not given\n" in _memo(result)
