"""The wording and the layouts that printed annual reports use, with made-up figures."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from src.engine.drivers import DriverCalibrator
from src.ingestion.normalizer import NormalizedFinancials, fields_named
from src.ingestion.pdf_files import read_pdf
from tests.made_files import FORMATS, read_file, workbook
from tests.made_pdfs import LEFT, RIGHT, Look, pdf

YEARS = ["31 March 2025", "31 March 2024"]
INCOME = [["Revenue from operations", 26, 12600, 12764], ["Other income", 27, 8, 7], ["Cost of materials consumed", 28, 6860, 7235],
          ["Finance costs", 29, 187, 140], ["Depreciation and amortisation expense", 4, 550, 565], ["Profit before tax", None, 490, 496],
          ["Total tax expense", None, 133, 137], ["Profit for the year", None, 357, 359]]
BALANCES = [["Property, plant and equipment", 4, 4467, 3962], ["Inventories", 9, 2830, 2977], ["Trade receivables", 10, 3247, 4102],
            ["Cash and cash equivalents", 11, 43, 47], ["Total assets", None, 11174, 11819], ["Equity share capital", 15, 1144, 1144],
            ["Other equity", 16, 6018, 5817], ["Total equity and liabilities", None, 11174, 11819]]
FIGURES = {
    "revenue": [12764, 12600], "other_income": [7, 8], "cogs": [7235, 6860], "interest": [140, 187], "depreciation": [565, 550], "pbt": [496, 490],
    "tax": [137, 133], "pat": [359, 357], "net_fixed_assets": [3962, 4467], "inventory": [2977, 2830], "receivables": [4102, 3247], "cash": [47, 43],
    "total_assets": [11819, 11174], "total_liab_equity": [11819, 11174],
}
WITH_ALL_LINES = {**FIGURES, "net_fixed_assets": [3962 + 17, 4467 + 15], "cash": [47 + 9, 43 + 7]}  # intangibles, other bank balances
# The directors give the main figures as well, rounded and for the whole group.
AT_A_GLANCE = [["Performance at a glance"], ["Particulars", *YEARS], ["Revenue from operations", 25000, 24000], ["Profit before tax", 900, 800],
               ["Profit for the year", 700, 600]]


def _figures(read: NormalizedFinancials) -> dict[str, list]:
    return {field: getattr(read, field) for field in FIGURES}


# ---- The heading "Note No." over two lines ----

NOTE_HEADINGS = {
    "both lines are full": [["Particulars", "Note", "As at", "As at"], ["", "No.", *YEARS]],
    "the years are on the lower line": [["Particulars", "Note", "", ""], ["", "No.", *YEARS]],
    "the names are headed on the lower line": [["", "Note", "", ""], ["Particulars", "No.", *YEARS]],
    "merged cells": [["Particulars", "Notes", "As at", "As at"], ["", "", *YEARS]],
    "in a single cell": [["Particulars", "Note No.", "As at", "As at"], ["", "", *YEARS]],
    "schedules": [["Particulars", "Schedule", "As at", "As at"], ["", "No.", *YEARS]],
}


@pytest.mark.parametrize("heading", NOTE_HEADINGS)
def test_the_heading_of_the_note_numbers_does_not_make_a_statement_a_note(tmp_path: Path, heading: str) -> None:
    income, balances = ([[title], *NOTE_HEADINGS[heading], *rows] for title, rows in (("Statement of profit and loss", INCOME), ("Balance sheet", BALANCES)))
    read = read_file(workbook(tmp_path, ("A", AT_A_GLANCE), ("B", income), ("C", balances)))
    assert (_figures(read), read.periods) == (FIGURES, YEARS[::-1])


@pytest.mark.parametrize("over_names, over_numbers", [("Particulars", "Ref"), ("", "Ref"), ("Particulars", "")])
@pytest.mark.parametrize("titles", [[["Notes"]], [["", "Notes"]], [["", "", "Notes"]], [["Notes", "", "(Rs. in lakhs)"]],
                                    [["Acme Traders", "Notes"], ["(Rs. in lakhs)"]]], ids=str)
def test_a_sheet_titled_notes_is_still_one_of_notes(tmp_path: Path, titles: list[list[str]], over_names: str, over_numbers: str) -> None:
    details = [["Revenue from operations", None, 99, 98], ["Other income", None, 9, 8], ["Profit before tax", None, 7, 6], ["Total tax expense", None, 5, 4],
               ["Profit for the year", None, 3, 2], ["Depreciation", None, 2, 1], ["Finance costs", None, 2, 1], ["EBITDA", None, 9, 8], ["Gross profit", None, 9, 8],
               ["Cost of materials consumed", None, 9, 8]]
    headings = [over_names, over_numbers, *YEARS]
    read = read_file(workbook(tmp_path, ("A", [*titles, headings, *details]), ("B", [headings, *INCOME]), ("C", [headings, *BALANCES])))
    assert _figures(read) == FIGURES


REPORT = ((42, LEFT), (394, RIGHT), (487, RIGHT), (566, RIGHT))
PRINTED_HEADINGS = {
    "the years beside both lines": (["Particulars", "Note\nNo.", "2024-2025", "2023-2024"], 0.5),
    "the years below": (["Particulars", "Note\nNo.", "Year ended\n\n31 March 2025", "Year ended\n\n31 March 2024"], 0),
    "the years on the lower line": (["Particulars", "Note\nNo.", "31 March 2025", "31 March 2024"], 1),
    "the years on the upper line": (["Particulars", "Note\nNo.", "31 March 2025", "31 March 2024"], 0),
}


def _with_letters(rows: list[list]) -> list[list]:
    return [[name, note and f"{note}(a)", *amounts] for name, note, *amounts in rows]


@pytest.mark.parametrize("noted", [list, _with_letters], ids=["numbers", "letters"])
@pytest.mark.parametrize("heading", PRINTED_HEADINGS)
def test_the_heading_of_the_note_numbers_is_read_as_one_in_a_pdf(tmp_path: Path, heading: str, noted: Callable[[list[list]], list[list]]) -> None:
    cells, beside = PRINTED_HEADINGS[heading]
    glance = [[row[0], None, *row[1:]] if len(row) > 1 else row for row in AT_A_GLANCE]
    pages = (glance, [["STATEMENT OF PROFIT AND LOSS"], cells, *noted(INCOME)], [["BALANCE SHEET"], cells, *noted(BALANCES)])
    read = read_file(pdf(tmp_path, *pages, look=Look(columns=REPORT, beside=beside, padding=5)))
    assert _figures(read) == FIGURES


def test_a_page_titled_notes_above_a_year_is_still_one_of_notes_in_a_pdf(tmp_path: Path) -> None:
    headings = ["Particulars", "Ref", *YEARS]
    details = [[name, note, 9, 8] for name, note, *_ in [*INCOME, ["EBITDA", None], ["Gross profit", None]]]
    pages = ([["", "", "Notes"], headings, *details], [["Statement of profit and loss"], headings, *INCOME], [["Balance sheet"], headings, *BALANCES])
    assert _figures(read_file(pdf(tmp_path, *pages, look=Look(columns=REPORT, padding=5)))) == FIGURES


# ---- Marks such as "(a)" in a column of their own ----

@pytest.mark.parametrize("write", FORMATS)
@pytest.mark.parametrize("mark", ["(a)", "a)", "a.", "(iv)", "IV.", "A", "II"])
def test_a_mark_beside_a_name_is_not_the_name(tmp_path: Path, write, mark: str) -> None:
    marked = {"Property, plant and equipment", "Cash and cash equivalents"}
    rows = [[mark, name, *amounts] if name in marked else [name, "", *amounts] for name, _, *amounts in [*INCOME, *BALANCES]]
    rows.insert(-3, ["(b) Intangible assets", "", 15, 17])
    rows.insert(-3, ["(iii) Other bank balances", "", 7, 9])
    read = read_file(write(tmp_path, [["Particulars", "", *YEARS], *rows]))
    assert _figures(read) == WITH_ALL_LINES


STEPS = ((42, LEFT), (65, LEFT), (90, LEFT), (116, LEFT), (141, LEFT), (394, RIGHT), (484, RIGHT), (564, RIGHT))
MARKED = [  # five columns for the marks and the names, one for each step
    ["ASSETS"], ["1", "Non-current assets"], ["", "(a)", "Property, plant and equipment", "", 4, 4467, 3962], ["", "(b)", "Capital work-in-progress", "", 5, 255, 143],
    ["", "(c)", "Other intangible assets", "", 4, 15, 17], ["", "(d)", "Intangible assets under development", "", 5, "-", "-"], ["", "(e)", "Financial assets"],
    ["", "", "(i)", "Investments", 6, 16, 13], ["", "", "(ii)", "Other financial assets", 7, 72, 75], ["", "Total non-current assets", "", "", None, 4825, 4210],
    ["2", "Current assets"], ["", "(a)", "Inventories", "", 9, 2830, 2977], ["", "(b)", "Financial assets"], ["", "", "(i)", "Trade receivables", 10, 3247, 4102],
    ["", "", "(ii)", "Cash and cash equivalents", 11, 43, 47], ["", "", "(iii)", "Other bank balances", 12, 7, 9], ["", "Total current assets", "", "", None, 6349, 7609],
    ["TOTAL ASSETS", "", "", "", None, 11174, 11819], ["EQUITY AND LIABILITIES"], ["1", "Equity"], ["", "(a)", "Equity share capital", "", 15, 1144, 1144],
    ["", "(b)", "Other equity", "", 16, 6018, 5817], ["", "Total equity", "", "", None, 7162, 6961], ["2", "Current liabilities"],
    ["", "", "(i)", "Trade payables", 22], ["", "", "", ("(A)", "total outstanding dues of micro and small enterprises"), None, 185, 100],
    ["", "", "", ("(B)", "total outstanding dues of creditors other than micro and\nsmall enterprises"), None, 1414, 2763],
    ["TOTAL EQUITY AND LIABILITIES", "", "", "", None, 11174, 11819],
]


def test_names_set_in_step_by_step_behind_their_marks_are_read_in_a_pdf(tmp_path: Path) -> None:
    income = [[row[0], "", "", "", "", *row[1:]] for row in INCOME]
    headings = ["Particulars", "", "", "", "", "Note No.", *YEARS]
    balances = [[*row[:3], *(row[3] if isinstance(row[3], tuple) else (row[3], "")), *row[4:]] if len(row) > 3 else row for row in MARKED]
    path = pdf(tmp_path, [["Statement of profit and loss"], headings, *income], [["Balance sheet"], headings, *balances], look=Look(columns=STEPS, padding=2))
    read, names = read_file(path), set(read_pdf(path)[1].iloc[:, 0])
    assert (_figures(read), read.payables) == (WITH_ALL_LINES, [2863, 1599])
    assert {"(b) Capital work-in-progress", "(B) total outstanding dues of creditors other than micro and small enterprises"} <= names


# ---- Losses, tax credits and the totals ----

@pytest.mark.parametrize("name", [
    "Loss after tax for the year", "Loss after tax", "Loss for the year", "Profit/(Loss) for the period", "Profit / (Loss) for the year", "Profit (Loss) for the year",
    "(Loss)/Profit for the year", "Profit/(Loss) after tax", "XI. Profit/(Loss) for the period (IX + X)", "IX Profit/(loss) for the year", "Net loss after tax",
    "Loss for the year from continuing operations", "Profit or loss for the year", "Surplus/(Deficit) for the year", "Profit after income tax", "Net loss"])
def test_the_result_after_tax_is_known_whether_profit_or_loss(name: str) -> None:
    assert fields_named(name.lower()) == {"pat"}


@pytest.mark.parametrize("name", [
    "Total comprehensive loss for the year", "Total comprehensive income/(loss) for the year", "Other comprehensive loss for the year", "Exchange loss for the year",
    "Actuarial (gain)/loss for the year", "Loss before tax for the year", "Loss for the year before tax", "Allowance for expected credit loss for the year"])
def test_what_only_sounds_like_the_result_after_tax_is_not_taken_for_it(name: str) -> None:
    assert "pat" not in fields_named(name.lower())


@pytest.mark.parametrize("name", ["TOTAL EQUITY AND LIABILITY", "Total equity & liabilities", "Total liability and equity", "Total liabilities and shareholders' equity"])
def test_the_total_of_equity_and_liabilities_is_known(name: str) -> None:
    assert fields_named(name.lower()) == {"total_liab_equity"}


@pytest.mark.parametrize("name", ["Total current liabilities", "Total liabilities", "Total non-current liabilities"])
def test_liabilities_alone_are_not_the_total_of_the_balance_sheet(tmp_path: Path, name: str) -> None:
    rows = [["Particulars", *YEARS], ["Revenue from operations", 182, 7], ["Total assets", 265, 339], ["Equity share capital", 64, 64], ["Other equity", 154, 236],
            ["Total equity", 218, 300], [name, 47, 39]]
    read = read_file(workbook(tmp_path, rows))
    assert read.total_liab_equity == [None, None]
    assert read.other_liabilities in ([39, 47], [None, None])  # and not what is left of them after the equity


LOSS = [["Revenue from operations", 182, 7], ["Cost of materials consumed", 82, 12], ["Employee benefits expense", 104, 98], ["Other expenses", 190, 139],
        ["Loss before tax for the year", -194, -242], ["Current tax", "-", "-"], ["Deferred tax", 110, -57], ["Total tax expense", 110, -57],
        ["Loss after tax for the year", -304, -185]]


@pytest.mark.parametrize("write", FORMATS)
def test_a_tax_credit_lowers_the_loss(tmp_path: Path, write) -> None:
    read = read_file(write(tmp_path, [["Particulars", *YEARS], *LOSS]))
    assert (read.pbt, read.tax, read.pat) == ([-242, -194], [-57, 110], [-185, -304])


@pytest.mark.parametrize("before, after", [("Loss before tax", "Net loss"), ("Loss before tax for the year", "Loss for the year")])
@pytest.mark.parametrize("amounts, results", [([122, 138, 132, 143], [-138, -122, -143, -132]), ([-122, -138, -132, -143], [-138, -122, -143, -132]),
                                              ([122, 0, 132, None], [0, -122, None, -132])], ids=["no minus", "with a minus", "a year without a loss"])
def test_a_loss_is_one_with_and_without_a_minus(tmp_path: Path, before: str, after: str, amounts: list, results: list) -> None:
    rows = [["Particulars", *YEARS], ["Revenue from operations", 182, 150], ["Total costs", 304, 288], [before, *amounts[:2]], ["Tax expense", 10, 5],
            [after, *amounts[2:]]]
    read = read_file(workbook(tmp_path, rows))
    assert ([*read.pbt, *read.pat], read.tax) == (results, [5, 10])


@pytest.mark.parametrize("before, after", [("Profit/(Loss) before tax", "Profit/(Loss) for the year"), ("Net income (loss) before tax", "Net income (loss)"),
                                           ("Profit before tax", "Profit after tax")])
@pytest.mark.parametrize("earlier", [(-30, -35), (35, 30)], ids=["a loss before", "profits only"])
def test_a_line_for_profits_and_losses_is_read_as_printed(tmp_path: Path, before: str, after: str, earlier: tuple[int, int]) -> None:
    rows = [["Particulars", *YEARS], ["Revenue from operations", 182, 150], [before, 40, earlier[0]], ["Tax expense", 10, 5], [after, 30, earlier[1]]]
    read = read_file(workbook(tmp_path, rows))
    assert (read.pbt, read.pat) == ([earlier[0], 40], [earlier[1], 30])


@pytest.mark.parametrize("rows, tax", [
    ([["Cost of sales", -600, -500], ["Profit before tax", 400, 300], ["Tax expense", -100, -75], ["Profit after tax", 300, 225]], [75, 100]),
    ([["Cost of sales", 600, 500], ["Profit before tax", 400, 300], ["Less: Tax expense", -100, -75], ["Profit after tax", 300, 225]], [75, 100]),
    ([["Cost of sales", -600, -500], ["Loss before tax", -400, -300], ["Tax expense", 100, 75], ["Loss after tax", -300, -225]], [-75, -100]),
    ([["Cost of sales", 600, 500], ["Profit before tax", 400, 300], ["Tax expense", -100, -75]], [75, 100]),
    ([["Cost of sales", 600, 500], ["Loss before tax", -400, -300], ["Tax expense", -100, -75], ["Share of loss of an associate", -10, -5],
      ["Loss after tax", -310, -230]], [-75, -100]),
    ([["Cost of sales", 600, 500], ["Profit before tax", 400, 300], ["Tax expense", 100, 75], ["Net profit", 400, 300]], [75, 100]),
], ids=["costs with a minus", "only the tax with a minus", "a credit among costs with a minus", "no profit after tax", "another line below the tax",
        "the same profit before and after"])
def test_the_profits_show_whether_the_tax_is_a_cost(tmp_path: Path, rows: list[list], tax: list[float]) -> None:
    read = read_file(workbook(tmp_path, [["Particulars", *YEARS], ["Revenue from operations", 1000, 800], *rows]))
    assert read.tax == tax


def test_a_tax_credit_does_not_show_the_tax_rate() -> None:
    history = {"revenue": [900.0, 1000.0], "ebitda": [150.0, 200.0], "pbt": [100.0, 100.0], "debt": [0.0, 0.0]}
    calibrate = DriverCalibrator().calibrate
    assert calibrate({**history, "tax": [30.0, -20.0]}).effective_tax_rate == pytest.approx(0.30)
    assert calibrate({**history, "tax": [-10.0, -20.0]}).effective_tax_rate == pytest.approx(0.25)


# ---- Cash flow statements ----

FLOWS = [["Loss before tax", -194, -242], ["Operating loss before working capital changes", -142, -229], ["Cash generated from operations", -240, -206],
         ["Income tax paid (net of refunds)", -1, -2], ["Net cash generated used in operating activities", -241, -208],
         ["Net cash generated from /(used in) investing activities", 111, -100], ["Net cash generated from financing activities (C)", 222, 303],
         ["Net increase/ (decrease) in cash and cash equivalents (A+B+C)", 92, -5], ["Cash and cash equivalents at the beginning of the year", 9, 14],
         ["Cash and cash equivalents at the end of the year (D+E)", 101, 9]]


@pytest.mark.parametrize("change", ["Net increase/ (decrease) in cash and cash equivalents (A+B+C)", "Net (decrease)/increase in cash and cash equivalents",
                                    "Net increase / (decrease) in cash & cash equivalents", "Net increase or decrease in cash", "Net change in cash", "NET CHANGES IN CASH & CASH EQUIVALENTS(A+B+C)",
                                    "Net decrease in cash and cash equivalents"])
def test_the_lines_of_a_cash_flow_statement_are_told_apart(tmp_path: Path, change: str) -> None:
    flows = [[change, *row[1:]] if row[0].startswith("Net increase") else row for row in FLOWS]
    headings = ["Particulars", *YEARS]
    read = read_file(workbook(tmp_path, ("A", [headings, *LOSS]), ("B", [["Cash flow statement"], headings, *flows])))
    assert (read.cfo, read.cfi, read.cff) == ([-208, -241], [-100, 111], [303, 222])
    assert (read.net_change_in_cash, read.opening_cash, read.closing_cash) == ([-5, 92], [14, 9], [9, 101])


@pytest.mark.parametrize("before, after", [
    ("Net cash from operating activities before tax", "Net cash from operating activities"),
    ("Cash flow from operating activities before tax", "Cash flow from operating activities"),
    ("Cash generated from operating activities", "Net cash from operating activities"), ("Net cash generated from operations", "Net cash from operating activities"),
    ("Cash generated from operations", "Net cash from operations")])
def test_the_cash_from_operations_is_that_after_tax(tmp_path: Path, before: str, after: str) -> None:
    rows = [["Particulars", *YEARS], *LOSS, [before, -240, -206], ["Income tax paid", -1, -2], [after, -241, -208]]
    assert read_file(workbook(tmp_path, rows)).cfo == [-208, -241]


@pytest.mark.parametrize("head", [["", "", "", "Annual Report 2024-25"], ["Acme Limited", "", "", "Annual Report 2024-25"],
                                  ["28th ANNUAL REPORT 2024-2025"]], ids=str)
def test_a_statement_goes_on_below_the_name_of_the_report_on_the_next_page(tmp_path: Path, head: list[str]) -> None:
    headings, title = ["Particulars", "Note", *YEARS], ["Cash flow statement for the year ended 31 March 2025"]
    flows = [[row[0], None, *row[1:]] for row in [*FLOWS[:5], ["Printing of the annual report", -3, -4], *FLOWS[5:]]]
    path = pdf(tmp_path, [["Statement of profit and loss"], headings, *INCOME], [head, ["Balance sheet"], headings, *BALANCES],
               [title, headings, *flows[:5]], [head, *flows[5:]], look=Look(columns=REPORT, padding=5))
    read, names = read_file(path), [name for table in read_pdf(path)[2:] for name in table.iloc[:, 0]]
    assert (_figures(read), read.cfo, read.cfi, read.closing_cash) == (FIGURES, [-208, -241], [-100, 111], [9, 101])
    assert names == [name for name, *_ in flows]


def test_cash_generated_from_operations_counts_when_there_is_no_other_line(tmp_path: Path) -> None:
    rows = [["Particulars", *YEARS], *LOSS, ["Cash generated from operations", -240, -206]]
    assert read_file(workbook(tmp_path, rows)).cfo == [-206, -240]
