"""Where the names of the lines may stand in a file, and what may stand beside, below or between them."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.ingestion.normalizer import NormalizedFinancials
from tests.made_files import FORMATS, read_file, typed, workbook

FY = ["FY24", "FY25"]
HEAD = ["Particulars", *FY]
LINES = [["Revenue from operations", 1380, 1560], ["Cost of goods sold", 700, 760], ["Employee benefit expense", 150, 160],
         ["Trade receivables", 300, 360], ["Cash and bank balances", 90, 110], ["Total assets", 1021, 1218]]
GROUPS = ["Income", "Expenses", "Expenses", "Current assets", "Current assets", "Assets"]
ROMAN = ["I", "II", "III", "IV", "V", "VI"]
FIGURES = {"revenue": [1380, 1560], "cogs": [700, 760], "operating_costs": [150, 160], "receivables": [300, 360], "cash": [90, 110],
           "total_assets": [1021, 1218]}


def _numbered(rows: list[list]) -> list[list]:
    return [[number, *row] for number, row in enumerate(rows, 1)]


def _figures(read: NormalizedFinancials) -> dict[str, list]:
    return {field: getattr(read, field) for field in FIGURES}


LAYOUTS = {
    "serial numbers": [["S.No", *HEAD], *_numbered(LINES)],
    "serial numbers without a heading": [["", *HEAD], *_numbered(LINES)],
    "titles above serial numbers": [["Acme Traders Pvt Ltd"], ["Balance Sheet as at 31 March 2025"], [], ["Sr. No.", *HEAD], *_numbered(LINES)],
    "account codes": [["GL Code", "Account", *FY], *([4000 + 10 * place, *line] for place, line in enumerate(LINES))],
    "codes with letters": [["Code", "Account", *FY], *([f"IN-{place:03}", *line] for place, line in enumerate(LINES))],
    "a group beside each line": [["Group", "Ledger", *FY], *([group, *line] for group, line in zip(GROUPS, LINES))],
    "the statement beside each line": [["Statement", "Line item", *FY], *(["Profit and loss" if place < 3 else "Balance sheet", *line]
                                                                         for place, line in enumerate(LINES))],
    "the company and the currency": [["Entity", "Currency", "Line item", *FY], *(["Acme Traders", "USD", *line] for line in LINES)],
    "numbers and notes": [["", "Particulars", "Note No.", *FY], *([ROMAN[place], name, 20 + place, *amounts]
                                                                for place, (name, *amounts) in enumerate(LINES))],
    "totals in the first column": [["Particulars", "", *FY], ["Revenue from operations", "", 1380, 1560], ["Expenses"], *(["", *line] for line in LINES[1:3]),
                                   ["Assets"], *(["", *line] for line in LINES[3:5]), ["Total assets", "", 1021, 1218]],
    "the total below the numbers": [["S.No", *HEAD], *_numbered(LINES[:5]), ["Total assets", "", 1021, 1218]],
    "names in the third column": [["", "", *HEAD], ["I", "Income"], ["", "(a)", *LINES[0]], ["II", "Expenses"], ["", "(a)", *LINES[1]],
                                  ["", "(b)", *LINES[2]], ["III", "Assets"], ["", "(a)", *LINES[3]], ["", "(b)", *LINES[4]],
                                  ["", "Total assets", "", 1021, 1218]],
    "names set in step by step": [["", "", "", *FY], ["Income"], ["", "Sales", "", 1380, 1560], ["", "Cost of goods sold", "", 700, 760], ["Expenses"],
                                  ["", "", "Employee benefit expense", 150, 160], ["Assets"], ["", "", "Trade receivables", 300, 360],
                                  ["", "", "Cash and bank balances", 90, 110], ["", "Total assets", "", 1021, 1218]],
    "a group after the name": [["Ledger", "Group", *FY], *([name, group, *amounts] for group, (name, *amounts) in zip(GROUPS, LINES))],
    "remarks after the amounts": [[*HEAD, "Remarks"], *([*line, f"{line[0]} went up"] for line in LINES)],
}


@pytest.mark.parametrize("write", FORMATS)
@pytest.mark.parametrize("layout", LAYOUTS)
def test_the_lines_are_read_wherever_their_names_stand(tmp_path, write, layout):
    read = read_file(write(tmp_path, LAYOUTS[layout]))
    assert (_figures(read), read.periods) == (FIGURES, FY)


@pytest.mark.parametrize("write", FORMATS)
@pytest.mark.parametrize("rows", [
    pytest.param([["S.No", "Particulars", "Amount"], *([place, name, last] for place, (name, _, last) in enumerate(LINES, 1))], id="serial numbers"),
    pytest.param([["Particulars", "Amount", "Remarks"], *([name, last, f"{name} went up"] for name, _, last in LINES)], id="remarks"),
    pytest.param([["Group", "Ledger", "Amount"], *([group, name, last] for group, (name, _, last) in zip(GROUPS, LINES))], id="a group"),
    pytest.param([["Ledger", "Group", "Amount"], *([name, group, last] for group, (name, _, last) in zip(GROUPS, LINES))], id="a group after the name"),
])
def test_a_column_of_texts_is_not_a_year(tmp_path, write, rows):
    read = read_file(write(tmp_path, rows))
    assert (_figures(read), read.periods) == ({field: [last] for field, (_, last) in FIGURES.items()}, ["Amount"])


@pytest.mark.parametrize("write", FORMATS)
@pytest.mark.parametrize("heading", ["Year", "Financial Year", "Period", "Date"])
def test_the_year_beside_each_line_is_not_an_amount(tmp_path, write, heading):
    read = read_file(write(tmp_path, [["Particulars", heading, "Amount"], *([name, 2025, last] for name, _, last in LINES)]))
    assert (_figures(read), read.periods) == ({field: [last] for field, (_, last) in FIGURES.items()}, ["Amount"])


@pytest.mark.parametrize("write", FORMATS)
def test_projected_years_with_numbers_are_columns_of_amounts(tmp_path, write):
    read = read_file(write(tmp_path, [["Particulars", "Year 1", "Year 2"], *LINES]))
    assert (_figures(read), read.periods) == (FIGURES, ["Year 1", "Year 2"])


@pytest.mark.parametrize("write", FORMATS)
def test_names_that_are_not_known_are_still_found_beside_their_numbers(tmp_path, write):
    rows = [["No", "Head", *FY], *_numbered([["Top line", 1380, 1560], ["Liquid funds held", 90, 110], ["Sum of assets", 1021, 1218]])]
    read = read_file(write(tmp_path, rows))
    assert (read.revenue, read.cash, read.total_assets) == ([1380, 1560], [90, 110], [1021, 1218])


@pytest.mark.parametrize("write", FORMATS)
def test_what_stands_beside_the_names_still_says_what_the_amounts_are(tmp_path, write):
    rows = [["(Amounts in thousands)", "Currency", "Line item", *FY], *([place, "USD", *line] for place, line in enumerate(LINES, 1))]
    read = read_file(write(tmp_path, rows))
    assert (read.currency, read.currency_named, read.unit, read.revenue) == ("USD", True, "Thousands", [1380, 1560])


@pytest.mark.parametrize("write", FORMATS)
@pytest.mark.parametrize("beside", [["S.No", "Particulars"], ["Particulars", "Note"]], ids=" ".join)
def test_a_total_without_a_name_or_a_number_changes_nothing(tmp_path, write, beside):
    lines = [["Revenue from operations", 14800, 13100], ["Other income", 120, 100], ["", 14920, 13200], ["Cost of materials consumed", 8600, 7700],
             ["Profit before tax", 1120, 750], ["Total assets", 8750, 7840], ["", 8750, 7840]]
    numbered = [(place if name else "", name, amounts) for place, (name, *amounts) in enumerate(lines, start=1)]
    rows = [[number, name, *amounts] if beside[0] == "S.No" else [name, number, *amounts] for number, name, amounts in numbered]
    read = read_file(write(tmp_path, [[*beside, "FY25", "FY24"], *rows]))
    assert (read.periods, read.revenue, read.cogs, read.pbt, read.total_assets) == (
        ["FY24", "FY25"], [13100, 14800], [7700, 8600], [750, 1120], [7840, 8750])


@pytest.mark.parametrize("write", FORMATS)
@pytest.mark.parametrize("numbered", [False, True], ids=["names first", "numbers first"])
def test_a_total_without_a_name_is_not_a_cost(tmp_path, write, numbered):
    lines = _numbered(LINES)
    rows = [["S.No", *HEAD], *lines[:3], ["", "", 850, 920], *lines[3:]]
    assert _figures(read_file(write(tmp_path, rows if numbered else [row[1:] for row in rows]))) == FIGURES


@pytest.mark.parametrize("write", FORMATS)
def test_a_numbered_line_without_a_name_leaves_the_costs_open(tmp_path, write):
    rows = [["S.No", *HEAD], *_numbered([*LINES[:3], ["", 300, 400], *LINES[3:]])]
    read = read_file(write(tmp_path, rows))
    assert (read.revenue, read.operating_costs) == ([1380, 1560], [None, None])


@pytest.mark.parametrize("write", FORMATS)
@pytest.mark.parametrize("rows", [
    pytest.param([["Entity", "Line item", *FY], *(["Acme India", *line] for line in LINES), *(["Acme US", name, a * 3, b * 3] for name, a, b in LINES)],
                 id="two companies"),
    pytest.param([["Year", "Line item", "Amount"], *([2024, name, a] for name, a, _ in LINES), *([2025, name, b] for name, _, b in LINES)],
                 id="two years"),
    pytest.param([["Line item", "Year", "Amount"], *([name, 2024, a] for name, a, _ in LINES), *([name, 2025, b] for name, _, b in LINES)],
                 id="years after the names"),
    pytest.param([["Line item", "Period", "Amount"], *([name, period, value] for name, a, b in LINES for period, value in (("FY24", a), ("FY25", b)))],
                 id="years in turn"),
])
def test_several_sets_of_accounts_one_below_the_other_are_not_read_as_one(tmp_path, write, rows):
    with pytest.raises(ValueError, match="Revenue from operations.*several sets of accounts"):
        read_file(write(tmp_path, rows))


@pytest.mark.parametrize("write", FORMATS)
@pytest.mark.parametrize("rows", [
    pytest.param([["Liabilities", "Amount", "Assets", "Amount"], ["Capital account", 500, "Fixed assets", 400], ["Loans", 300, "Sundry debtors", 300],
                  ["Sundry creditors", 200, "Cash in hand", 300], ["Total", 1000, "Total", 1000]], id="balance sheet"),
    pytest.param([["Particulars", "Amount", "Particulars", "Amount"], ["To Opening stock", 50, "By Sales", 1560], ["To Purchases", 760, "By Closing stock", 60],
                  ["To Gross profit", 810, "", ""], ["To Salaries", 160, "By Gross profit", 810], ["To Net profit", 650, "", ""]], id="profit and loss"),
    pytest.param([["Liabilities", "31-Mar-25", "Assets", "31-Mar-25"], ["Capital account", 500, "Fixed assets", 400], ["Loans", 300, "Sundry debtors", 300],
                  ["Sundry creditors", 200, "Cash in hand", 300], ["Total", 1000, "Total assets", 1000]], id="with years"),
])
def test_two_sided_accounts_are_not_read_as_one_list(tmp_path, write, rows):
    read = read_file(write(tmp_path, rows))
    assert not any([*read.revenue, *read.total_assets])


@pytest.mark.parametrize("write", FORMATS)
@pytest.mark.parametrize("headings", [["S.No", "Particulars"], ["", "Head of Account"], ["Code", "Name of Ledger"], ["", "Name"]], ids=" ".join)
def test_a_numbered_trial_balance_is_read(tmp_path, write, headings):
    balances = [["Sales Accounts", "", 1200000], ["Purchase Accounts", 700000, ""], ["Cash-in-Hand", 50000, ""], ["Capital Account", "", 300000],
                ["Sundry Debtors", 90000, ""]]
    read = read_file(write(tmp_path, [[*headings, "Debit", "Credit"], *_numbered(balances)]))
    assert (read.periods, read.revenue, read.cogs, read.cash) == (["Current year"], [1200000], [700000], [50000])


@pytest.mark.parametrize("write", FORMATS)
def test_numbered_groups_of_a_tally_export_are_added_up(tmp_path, write):
    groups = [["Sales Accounts", 1100000, 1200000], ["Purchase Accounts", 650000, 700000], ["Cash-in-Hand", 40000, 50000],
              ["Capital Account", 300000, 300000], ["Sundry Debtors", 80000, 90000]]
    read = read_file(write(tmp_path, [["S.No", *HEAD], *_numbered(groups)]))
    assert (read.revenue, read.cogs, read.cash) == ([1100000, 1200000], [650000, 700000], [40000, 50000])


def test_numbered_lines_of_a_json_file_are_read(tmp_path):
    path = tmp_path / "accounts.json"
    path.write_text(json.dumps([dict(zip(["S.No", *HEAD], row)) for row in _numbered(LINES)]), encoding="utf-8")
    assert _figures(read_file(path)) == FIGURES


@pytest.mark.parametrize("write", FORMATS)
@pytest.mark.parametrize("name", ["Notes payable", "Notes payable to bank", "*Notes payable", "Note payable - HDFC"])
def test_a_line_that_starts_like_a_footnote_is_read_when_it_has_amounts(tmp_path, write, name):
    read = read_file(write(tmp_path, [HEAD, *LINES, [name, 400, 500]]))
    assert (read.debt, _figures(read)) == ([400, 500], FIGURES)


@pytest.mark.parametrize("write", FORMATS)
@pytest.mark.parametrize("footnote", [["Note: figures are provisional"], ["Note 1", "Figures are provisional"], ["* cash includes deposits"],
                                      ["Source: our own books, income and assets"], ["Notes to accounts", 1, 2], ["Note No.", 1, 2]], ids=lambda row: row[0])
def test_a_footnote_changes_nothing(tmp_path, write, footnote):
    assert _figures(read_file(write(tmp_path, [HEAD, *LINES, footnote]))) == FIGURES


@pytest.mark.parametrize("write", FORMATS)
def test_the_unit_in_a_footnote_is_kept(tmp_path, write):
    assert read_file(write(tmp_path, [HEAD, *LINES, ["* All amounts are in Rs. lakhs"]])).unit == "Lakhs"


def _text(folder: Path, *lines: str, encoding: str = "utf-8") -> Path:
    path = folder / "accounts.csv"
    path.write_text("\n".join(lines), encoding=encoding)
    return path


CELLS = [",".join(map(str, line)) for line in LINES]


@pytest.mark.parametrize("lines", [
    pytest.param([",".join(HEAD), *(f"{line}," for line in CELLS)], id="every line of amounts"),
    pytest.param([",".join(HEAD), *(f"{line},,," for line in CELLS)], id="three of them"),
    pytest.param([f"{line}," for line in [",".join(HEAD), *CELLS]], id="every line"),
    pytest.param([",".join(HEAD), f"{CELLS[0]},", *CELLS[1:]], id="the first line of amounts"),
    pytest.param([",".join(HEAD), *(line + "," * (place % 2) for place, line in enumerate(CELLS))], id="every other line"),
    pytest.param([",".join(HEAD), *(f"{line},went up in 2025" for line in CELLS)], id="a remark without a heading"),
])
def test_a_comma_too_many_at_the_end_of_a_line_changes_nothing(tmp_path, lines):
    read = read_file(_text(tmp_path, *lines))
    assert (_figures(read), read.periods) == (FIGURES, FY)


def test_a_line_without_an_amount_for_the_last_year_may_end_with_commas(tmp_path):
    read = read_file(_text(tmp_path, ",".join(HEAD), *CELLS, "Inventories,90,,", "Trade payables,,80,,,"))
    assert (_figures(read), read.inventory, read.payables) == (FIGURES, [90, None], [None, 80])


def test_a_name_with_a_comma_and_a_blank_last_year_are_told_apart(tmp_path):
    read = read_file(_text(tmp_path, ",".join(HEAD), *CELLS, "Trade payables, net,80,"))
    assert (_figures(read), read.payables) == (FIGURES, [80, None])


@pytest.mark.parametrize("dates", [["December 31, 2024", "December 31, 2023"], ["As of Mar 31, 2025", "As of Mar 31, 2024"],
                                   ["Year ended June 30, 2025 (audited)", "Year ended June 30, 2024 (audited)"]])
def test_an_american_date_needs_no_quotation_marks(tmp_path, dates):
    lines = [f"{name},{after},{before}" for name, before, after in LINES]
    read = read_file(_text(tmp_path, f"Accounts as of {dates[0]}", f"Particulars,{dates[0]},{dates[1]}", *lines, f"Inventories at {dates[0]},90,80"))
    assert (_figures(read), read.periods, read.inventory) == (FIGURES, dates[::-1], [80, 90])


def test_a_name_with_a_comma_needs_no_quotation_marks(tmp_path):
    lines = [*CELLS, "Property, plant and equipment,500,600", "Long-term borrowings,secured, from banks,400,500,"]
    read = read_file(_text(tmp_path, ",".join(HEAD), *lines))
    assert (_figures(read), read.net_fixed_assets, read.debt) == (FIGURES, [500, 600], [400, 500])


def test_a_name_with_a_comma_is_found_between_a_number_and_a_note(tmp_path):
    lines = [f"{place},{name},{20 + place},{a},{b}" for place, (name, a, b) in enumerate(LINES, 1)]
    read = read_file(_text(tmp_path, "S.No,Particulars,Note,FY24,FY25", *lines, "7,Property, plant and equipment,27,500,600"))
    assert (_figures(read), read.net_fixed_assets) == (FIGURES, [500, 600])


@pytest.mark.parametrize("line", ["Fixed assets,Property, plant and equipment,500,600", "Fixed assets,Property, plant and equipment,500,600,",
                                  "Fixed assets,Property, plant and equipment,500,600,new machines, mostly"])
def test_a_name_with_a_comma_is_not_joined_to_its_group(tmp_path, line):
    lines = [f"{group},{cells}" for group, cells in zip(GROUPS, CELLS)]
    read = read_file(_text(tmp_path, "Group,Ledger,FY24,FY25", *lines, "Liabilities,Trade payables,120,130,a remark", line))
    assert (_figures(read), read.net_fixed_assets, read.payables) == (FIGURES, [500, 600], [120, 130])


@pytest.mark.parametrize("line", ["Total assets,1,021,1,218", "Total assets,1,021,1218", "Total assets,n.m.,1218,restated"])
def test_a_line_that_cannot_be_told_apart_is_not_left_out_silently(tmp_path, line):
    with pytest.raises(ValueError, match="Line 7 .*Total assets.*quotation marks"):
        read_file(_text(tmp_path, ",".join(HEAD), *CELLS[:5], line))


@pytest.mark.parametrize("line", ["Fixed assets,Property,plant and equipment,500,600", "Fixed assets, Property, plant and equipment, 500, 600"])
def test_a_name_that_could_belong_to_its_group_is_not_guessed(tmp_path, line):
    lines = [f"{group},{cells}" for group, cells in zip(GROUPS, CELLS)]
    with pytest.raises(ValueError, match="Line 8 .*Fixed assets.*quotation marks"):
        read_file(_text(tmp_path, "Group,Ledger,FY24,FY25", *lines, line))


def test_a_wider_table_below_does_not_stop_the_reading(tmp_path):
    quarters = ["", "Quarter,Q1,Q2,Q3,Q4", "Revenue from operations,360,380,400,420", "2025,1,2,3,4"]
    assert _figures(read_file(_text(tmp_path, ",".join(HEAD), *CELLS, *quarters))) == FIGURES


@pytest.mark.parametrize("separator", [",", "\t"])
def test_a_file_saved_as_unicode_text_is_read(tmp_path, separator):
    lines = [separator.join(map(str, row)) for row in [HEAD, *LINES]]
    assert _figures(read_file(_text(tmp_path, *lines, encoding="utf-16"))) == FIGURES


def test_the_message_about_a_line_counts_from_the_top_of_the_file(tmp_path):
    titles = ['"Acme Traders\n12, MG Road\nPune"', "Balance Sheet as at 31 March 2025", ""]
    with pytest.raises(ValueError, match="Line 12 .*Total assets"):
        read_file(_text(tmp_path, *titles, ",".join(HEAD), *CELLS[:5], "Total assets,1,021,1,218"))


@pytest.mark.parametrize("write", [typed, workbook])
def test_a_table_without_headings_below_a_title_is_read(tmp_path, write):
    read = read_file(write(tmp_path, [["Acme Traders"], *LINES]))
    assert _figures(read) == FIGURES and len(read.periods) == 2
