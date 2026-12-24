"""Files that begin with the company's name, its address or the name of the report, above the headings."""
from __future__ import annotations

import csv
from pathlib import Path

import openpyxl
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from src.engine.orchestrator import ModelOrchestrator
from src.ingestion.detector import StandardDetector
from src.ingestion.headings import heading_row
from src.ingestion.ingester import UniversalIngester
from src.ingestion.normalizer import NormalizedFinancials

# "12000" holds the letters of the year 2000: a row of figures must not be taken for the headings.
LINES = [["Revenue from operations", 12000, 13200], ["Cost of goods sold", 7000, 7600], ["Employee benefit expense", 1500, 1600],
         ["Accounts receivable", 12000, 12000], ["Cash and bank balances", 900, 1100], ["Total assets", 29000, 31900]]
TITLES = {
    "the name": [["Acme Traders Pvt Ltd"]],
    "name, address, report and unit": [["Acme Traders Pvt Ltd"], ["12, MG Road, Pune - 411001"],
                                       ["Balance Sheet as at 31 March 2025"], ["(Rs in lakhs)"]],
    "blank lines between": [["Acme Traders Pvt Ltd"], [], ["Statement of Profit and Loss"], []],
    "commas without quotation marks": [["Pune", " 411001"], ["Statement of Profit and Loss for the year ended March 31", " 2025"]],
    "details of the company": [["Company", "Acme Traders Pvt Ltd"], ["Company code", 1000], ["Share price", 250], ["Shares", 5000],
                               ["Statement", "Accounts as at 31-Mar-2025"]],
}
HEADINGS = [["Particulars", "FY24", "FY25"], ["", "2024", "2025"], ["Rs in lakhs", "31-Mar-24", "31-Mar-25"],
            ["Particulars", "Previous Year", "Current Year"], ["Name", "Older", "Newer"]]


def _typed(folder: Path, rows: list[list], separator: str = ",") -> Path:
    path = folder / "accounts.csv"
    with path.open("w", newline="", encoding="utf-8") as file:
        csv.writer(file, delimiter=separator).writerows(rows)
    return path


def _saved_by_excel(folder: Path, rows: list[list]) -> Path:
    """Excel makes every line of a CSV as wide as the widest."""
    width = max(map(len, rows))
    return _typed(folder, [[*row, *[""] * (width - len(row))] for row in rows])


def _workbook(folder: Path, *sheets: list[list]) -> Path:
    path, book = folder / "accounts.xlsx", openpyxl.Workbook()
    book.remove(book.active)
    for rows in sheets:
        sheet = book.create_sheet()
        for row in rows:
            sheet.append(row)
    book.save(path)
    return path


FORMATS = [_typed, _saved_by_excel, _workbook]


def _read(path: Path) -> NormalizedFinancials:
    return UniversalIngester().ingest_file(str(path))


@pytest.mark.parametrize("write", FORMATS)
@pytest.mark.parametrize("headings", HEADINGS, ids=" ".join)
@pytest.mark.parametrize("titles", TITLES)
def test_accounts_below_title_lines_are_read_like_any_others(tmp_path, write, titles, headings):
    read = _read(write(tmp_path, [*TITLES[titles], headings, *LINES]))
    assert (read.periods, read.revenue, read.total_assets) == (headings[1:], [12000, 13200], [29000, 31900])


@pytest.mark.parametrize("write", FORMATS)
@pytest.mark.parametrize("headings", [["Particulars", "FY25"], ["Particulars", "Amount"], ["", "Total"]], ids=" ".join)
def test_one_year_below_title_lines_is_read(tmp_path, write, headings):
    read = _read(write(tmp_path, [*TITLES["name, address, report and unit"], headings, *([name, last] for name, _, last in LINES)]))
    assert (read.periods, read.revenue, read.total_assets) == (headings[1:], [13200], [31900])


@pytest.mark.parametrize("write", FORMATS)
@pytest.mark.parametrize("headings", [[["Account Name", "Debit", "Credit"]], [["Particulars", "Closing Balance"], ["", "Debit", "Credit"]]],
                         ids=["one line", "two lines"])
def test_a_trial_balance_below_title_lines_is_read(tmp_path, write, headings):
    balances = [["Cash-in-Hand", 50000, ""], ["Sundry Debtors", 90000, ""], ["Purchase Accounts", 700000, ""], ["Sales Accounts", "", 1200000]]
    read = _read(write(tmp_path, [["Acme Traders Pvt Ltd"], ["Trial Balance as at March 31", " 2025"], *headings, *balances]))
    assert (read.periods, read.revenue, read.cogs, read.cash) == (["Current year"], [1200000], [700000], [50000])


@pytest.mark.parametrize("write", FORMATS)
@pytest.mark.parametrize(("above", "headings", "years"), [
    ([], ["Particulars", "Note", "2025", "2024"], ["2024", "2025"]),
    ([["Particulars", "Note", "As at", "As at"]], ["", "", "31 March 2025", "31 March 2024"], ["31 March 2024", "31 March 2025"]),
    ([["Particulars", "Note", "Current Year", "Previous Year"]], ["", "", "31-Mar-25", "31-Mar-24"], ["31-Mar-24", "31-Mar-25"]),
], ids=["one line", "as at", "this and last year"])
def test_a_line_that_names_the_years_heads_the_table(tmp_path, write, above, headings, years):
    lines = [[name, note, last, before] for note, (name, before, last) in enumerate(LINES, start=20)]
    read = _read(write(tmp_path, [*TITLES["the name"], *above, headings, *lines]))
    assert (read.periods, read.revenue, read.total_assets) == (years, [12000, 13200], [29000, 31900])


@pytest.mark.parametrize("write", FORMATS)
def test_a_line_below_the_years_does_not_replace_them(tmp_path, write):
    lines = [[name, before, "100%", last, "100%"] for name, before, last in LINES]
    read = _read(write(tmp_path, [*TITLES["the name"], ["Particulars", "FY24", "", "FY25", ""], ["", "Rs.", "%", "Rs.", "%"], *lines]))
    assert (read.periods, read.revenue) == (["FY24", "FY25"], [12000, 13200])


@pytest.mark.parametrize("write", FORMATS)
def test_a_title_beside_the_years_is_not_a_year(tmp_path, write):
    read = _read(write(tmp_path, [["Acme Traders: Balance Sheet as at 31 March 2025", "FY24", "FY25"], *LINES]))
    assert (read.periods, read.revenue) == (["FY24", "FY25"], [12000, 13200])


@pytest.mark.parametrize("write", FORMATS)
@pytest.mark.parametrize("row", [["", 8500, 9200], ["", "2024", "2025"]], ids=["a subtotal", "a second line of years"])
def test_a_row_without_a_name_does_not_stop_the_reading(tmp_path, write, row):
    read = _read(write(tmp_path, [*TITLES["the name"], ["", "2024", "2025"], *LINES[:3], row, *LINES[3:]]))
    assert (read.revenue, read.operating_costs, read.total_assets) == ([12000, 13200], [1500, 1600], [29000, 31900])


@pytest.mark.parametrize("write", FORMATS)
def test_a_cost_named_in_the_next_column_leaves_the_costs_open(tmp_path, write):
    rows = [["Particulars", "", "FY24", "FY25"], *([name, "", *amounts] for name, *amounts in LINES), ["", "Office hire", 300, 400]]
    assert _read(write(tmp_path, rows)).operating_costs == [None, None], "the listed costs are not all of them"


@pytest.mark.parametrize("write", FORMATS)
def test_two_columns_with_the_same_heading_are_both_read(tmp_path, write):
    read = _read(write(tmp_path, [*TITLES["the name"], ["Particulars", "Amount", "Amount"], *LINES]))
    assert (read.revenue, read.total_assets) == ([12000, 13200], [29000, 31900])


@pytest.mark.parametrize("write", FORMATS)
def test_a_year_without_a_heading_is_read_and_has_a_name(tmp_path, write):
    read = _read(write(tmp_path, [*TITLES["the name"], ["Particulars", "", "Amount"], *LINES]))
    assert read.revenue == [12000, 13200] and len(read.periods) == 2 and all(read.periods)


@pytest.mark.parametrize("write", FORMATS)
def test_what_the_title_lines_say_about_the_amounts_is_kept(tmp_path, write):
    read = _read(write(tmp_path, [*TITLES["name, address, report and unit"], HEADINGS[0], *LINES]))
    assert (read.unit, read.currency, read.currency_named) == ("Lakhs", "INR", True)


@pytest.mark.parametrize("write", FORMATS)
def test_title_lines_do_not_change_the_value(tmp_path, write):
    def valued(titles: list[list]) -> tuple[list[str], float]:
        base = ModelOrchestrator().run(_read(write(tmp_path, [*titles, HEADINGS[0], *LINES])), scenarios=["Base"])["Base"]
        return base["model_output"].periods, base["dcf_results"]["price_per_share"]

    years, value = valued(TITLES["the name"])
    assert (years, value) == valued([]) and years[0] == "FY26E"


@pytest.mark.parametrize("write", FORMATS)
def test_the_first_of_two_tables_gives_the_headings(tmp_path, write):
    rows = [["Profit & Loss", "FY24", "FY25"], *LINES[:3], ["Statement of position", "31-Mar-24", "31-Mar-25"], *LINES[3:]]
    for titles in ([], TITLES["the name"]):
        read = _read(write(tmp_path, [*titles, *rows]))
        assert (read.periods, read.revenue, read.total_assets) == (["FY24", "FY25"], [12000, 13200], [29000, 31900])


def test_a_sheet_that_is_not_filled_in_does_not_hide_the_others(tmp_path):
    top = [*TITLES["name, address, report and unit"], HEADINGS[0]]
    empty = [["Cash"], ["Total assets"], ["Total equity and liabilities"]]
    read = _read(_workbook(tmp_path, [*top, *LINES[:3]], [*top, *empty]))
    assert (read.periods, read.revenue, read.total_assets) == (["FY24", "FY25"], [12000, 13200], [None, None])


@pytest.mark.parametrize("separator", [";", "\t", "|"])
@pytest.mark.parametrize("titles", ["the name", "name, address, report and unit"])
def test_title_lines_do_not_hide_the_separator(tmp_path, separator, titles):
    lines = [[name, *(f"{amount * 10:,}" for amount in amounts)] for name, *amounts in LINES]
    read = _read(_typed(tmp_path, [*TITLES[titles], HEADINGS[0], *lines], separator))
    assert (read.periods, read.revenue) == (["FY24", "FY25"], [120000, 132000])


@pytest.mark.parametrize("title", ['"Acme Traders\n12, MG Road\nPune"', '1/2" Pipes and Fittings Co', '"Acme ""Best"" Traders"'],
                         ids=["line breaks", "a stray quotation mark", "quoted words"])
def test_a_title_may_hold_line_breaks_and_quotation_marks(tmp_path, title):
    path = _typed(tmp_path, [HEADINGS[0], *LINES])
    path.write_text(f"{title}\n{path.read_text(encoding='utf-8')}", encoding="utf-8")
    assert _read(path).revenue == [12000, 13200]


def test_a_very_long_remark_does_not_stop_the_reading(tmp_path):
    assert _read(_typed(tmp_path, [HEADINGS[0], *LINES, ["Remarks", "x" * 200_000, ""]])).revenue == [12000, 13200]


REVENUE = ["Revenue", "1200", "1300"]


@pytest.mark.parametrize(("lines", "heading"), [
    pytest.param([["Period", "01-04-2024", "31-03-2025"], ["Account Name", "Debit", "Credit"], ["Cash", "500", ""]], 1, id="debit and credit"),
    pytest.param([["Period", "01-04-2024", "31-03-2025"], ["", "2025", "2024"], REVENUE], 1, id="the first and last day of the year"),
    pytest.param([["Period", "01-04-2020", "31-03-2023"], ["Rs", "FY21", "FY22", "FY23"], [*REVENUE, "1400"]], 1, id="more years"),
    pytest.param([["Year", "2023-24", "2024-25"], ["Assessment Year", "2024-25", "2025-26"], REVENUE], 0, id="assessment years"),
    pytest.param([["Acme"], ["Particulars", "24", "25"], REVENUE], 1, id="years that look like amounts"),
    pytest.param([["Acme"], ["S.No", "Particulars", "FY24", "FY25"], ["1", *REVENUE]], 1, id="numbered lines"),
    pytest.param([["Company", "Acme"], ["Phone", "9812345678"], ["Code", "1000"], ["Particulars", "FY25"], REVENUE[:2]], 3, id="details"),
    pytest.param([["Company", "Acme"], ["Shares and price", "5000", "250"], ["Particulars", "FY24", "FY25"], REVENUE], 2, id="two in a line"),
    pytest.param([["Acme"], ["411001"], ["", "Total"], REVENUE[:2]], 2, id="a postal code"),
    pytest.param([["", "Total"], REVENUE[:2], ["Balance Sheet", "FY25"], ["Cash", "90"]], 0, id="a second table"),
    pytest.param([["Party", "Debit", "Credit"], *([f"Shop {n}", "9", ""] for n in range(30)), ["Party", "Debit", "Credit"], ["Shop", "9", ""]],
                 0, id="the heading again on the next page"),
    pytest.param([["Acme"], REVENUE, ["Balance Sheet", "FY24", "FY25"], ["Cash", "5", "6"]], None, id="only the second table has one"),
    pytest.param([["Acme"], REVENUE], None, id="none"),
    pytest.param([["Acme", "Pune", "India"], ["", "This Year", "Last Year"], REVENUE], 1, id="a title as wide as the years"),
    pytest.param([["Acme", "Pune", "India"], ["Particulars", "Older", "Newer"], REVENUE], 1, id="a title as wide as the table"),
    pytest.param([["Particulars", "", "FY25"], ["Exceptional items", "-", "-"], ["Revenue", "20", "1200"]], 0, id="a line of dashes"),
    pytest.param([["Name", "Older", "Newer"], ["Share capital", "2000", "1950"], REVENUE], 0, id="amounts that look like years"),
    pytest.param([["Acme"], ["Particulars", "Note", "FY24", "FY25"], ["Cash", "", "", ""]], 1, id="not filled in"),
    pytest.param([["Acme"], ["Balance Sheet"]], None, id="only titles"),
    pytest.param([], None, id="nothing"),
])
def test_the_line_that_heads_the_amounts_is_found(lines, heading):
    assert heading_row(lines) == heading


def test_the_site_reads_a_file_that_starts_with_the_name_of_the_company(tmp_path):
    from app import app

    path = _typed(tmp_path, [*TITLES["name, address, report and unit"], ["", "31-Mar-25", "31-Mar-24"], *([name, b, a] for name, a, b in LINES)])
    answer = TestClient(app).post("/api/v1/model/inspect-upload", files={"file": (path.name, path.read_bytes(), "text/csv")})
    assert answer.status_code == 200, answer.text
    accounts = answer.json()
    assert (accounts["periods"], accounts["unit"], accounts["currency"]) == (["31-Mar-24", "31-Mar-25"], "Lakhs", "INR")
    assert (accounts["standard"], accounts["summary"]["latest_revenue"]) == ("IND_AS", 13200)


@pytest.mark.parametrize("name", ["Daulat Ram & Sons", "Harris Trading Co", "Maurya Foods Pvt Ltd", "12, Barrackpore Trunk Road"])
def test_a_name_that_holds_the_letters_of_arr_is_not_a_start_up(tmp_path, name):
    read = _read(_typed(tmp_path, [[name], HEADINGS[0], *LINES]))
    assert (read.is_startup, read.standard) == (False, "IND_AS")


@pytest.mark.parametrize("line", ["ARR", "MRR (monthly)", "closing_mrr", "Net revenue retention", "Burn rate", "LTV/CAC", "GMV", "MAUs", "Cohorts"])
def test_the_figures_a_start_up_reports_are_still_recognised(line):
    accounts = pd.DataFrame([["Revenue", "10"], [line, "12"]], columns=["Metric", "FY25"])
    assert StandardDetector().detect_accounting_standard(accounts) == "STARTUP_MIS"
