"""Accounts in a PDF give the same figures as in Excel, however the page is laid out, and are refused where that is not certain."""
from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

import pymupdf
import pytest

from financial_engine.core.fiscal_years import year_end
from src.ingestion.accounts import read_accounts
from src.ingestion.normalizer import NormalizedFinancials
from src.ingestion.pdf_files import read_pdf
from tests.made_files import read_file, workbook
from tests.made_pdfs import CENTRE, LEFT, RIGHT, YEARS_APART, Look, draw_line, pdf
from tests.test_statement_tables import ASSET_LINES, BS, CF, COVER, FIGURES, INCOME, NOTES, OWED_LINES, PAGES, PL

LINES = [["ASSETS"], *ASSET_LINES, ["EQUITY AND LIABILITIES"], *OWED_LINES]
ACCOUNTS = [["Sunrise Agro Foods Private Limited"], ["Accounts (Rs. in lakhs)"], ["Particulars", "FY25", "FY24"], *INCOME, *LINES]
NOTED = Look(columns=((60, LEFT), (300, CENTRE), (400, RIGHT), (500, RIGHT)))
WIDE = Look(columns=((60, LEFT), (390, RIGHT), (540, RIGHT)), size=8, padding=2)  # room for "For the year ended 31 March 2025"


def _differences(read: NormalizedFinancials, times: float = 1) -> dict[str, list]:
    """The figures that are not as in the accounts. The costs matter only in a file that gives no profit."""
    expected = {field: [amount * times for amount in amounts] for field, amounts in FIGURES.items() if field != "operating_costs"}
    return {field: getattr(read, field) for field, amounts in expected.items() if getattr(read, field) != amounts}


def _cells(path: Path) -> list[list[str]]:
    """The headings and the lines of the first table, as they come out of the page."""
    table = read_pdf(path)[0]
    return [list(table.columns), *table.values.tolist()]


def _with(place: int, cells: list, rows: list[list]) -> list[list]:
    """The rows with one more column at this place, filled from the top. Titles have none."""
    left = iter(cells)
    return [[*row[:place], next(left), *row[place:]] if len(row) > 1 else row for row in rows]


def _wrapped(text: str, width: float, size: float) -> str:
    """The text on as many lines as it needs in a column of this width."""
    lines = [""]
    for word in text.split():
        longer = f"{lines[-1]} {word}".strip()
        lines = [*lines[:-1], longer] if pymupdf.get_text_length(longer, fontsize=size) <= width else [*lines, word]
    return "\n".join(lines)


@pytest.mark.parametrize("look", [
    pytest.param(Look(), id="no borders"),
    pytest.param(Look(ruled=True), id="borders"),
    pytest.param(Look(columns=((60, LEFT), (330, LEFT), (430, LEFT))), id="amounts to the left"),
    pytest.param(Look(columns=((60, LEFT), (350, CENTRE), (450, CENTRE))), id="amounts in the middle"),
    pytest.param(Look(columns=((60, LEFT), (244, RIGHT), (274, RIGHT))), id="columns close together"),
    pytest.param(Look(size=6, padding=1), id="small print"),
    pytest.param(Look(font="cour", size=8), id="typewriter"),
    pytest.param(Look(twice=True), id="bold printed twice"),
    pytest.param(Look(turned=90), id="sideways"),
    pytest.param(Look(turned=270), id="sideways the other way"),
    pytest.param(Look(turned=180), id="upside down"),
    pytest.param(Look(columns=((60, LEFT), (600, RIGHT), (780, RIGHT)), padding=1, across=True), id="a page across"),
    pytest.param(Look(columns=((60, LEFT), (600, RIGHT), (780, RIGHT)), padding=1, across=True, turned=90), id="a page across, stored upright"),
    pytest.param(Look(columns=((60, LEFT), (600, RIGHT), (780, RIGHT)), padding=1, across=True, turned=270), id="a page across, stored upright the other way"),
    pytest.param(Look(grouping=" "), id="a space in large amounts"),
    pytest.param(Look(grouping=" ", font="cour", size=8), id="a space in large amounts, by typewriter"),
    pytest.param(Look(grouping=" ", columns=((60, LEFT), (300, RIGHT), (340, RIGHT))), id="a space in large amounts close together"),
    pytest.param(Look(grouping=""), id="nothing in large amounts"),
])
def test_the_figures_do_not_depend_on_the_look_of_the_page(tmp_path: Path, look: Look) -> None:
    read = read_file(pdf(tmp_path, ACCOUNTS, look=look))
    assert (_differences(read), read.periods, read.unit) == ({}, ["FY24", "FY25"], "Lakhs")


@pytest.mark.parametrize("gap", [2, 4, 8])
@pytest.mark.parametrize("font", ["helv", "cour"])
def test_small_amounts_close_together_stay_two_amounts(tmp_path: Path, font: str, gap: float) -> None:
    """In crores, "148 131" are the sales of two years and not 148,131."""
    small = [[row[0], *(round(amount / 100) for amount in row[1:])] if len(row) > 1 else row for row in [*INCOME, *LINES]]
    look = Look(columns=((60, LEFT), (330, RIGHT), (330 + gap + pymupdf.get_text_length("148", font, 9), RIGHT)), font=font)
    read = read_file(pdf(tmp_path, [*ACCOUNTS[:2], *small], look=look))
    assert (read.revenue, read.total_assets) == ([148, 131], [88, 78])


@pytest.mark.parametrize("padding", [0, 4])
@pytest.mark.parametrize("beside", [pytest.param(0, id="at the top"), pytest.param(0.5, id="in the middle"), pytest.param(1, id="at the bottom")])
@pytest.mark.parametrize("letters", [str, str.title, str.upper])
def test_names_and_headings_over_several_lines(tmp_path: Path, letters: Callable[[str], str], beside: float, padding: float) -> None:
    longer = {"Property, plant and equipment": "Property, plant and equipment (including capital work-in-progress)",
              "Trade payables": "Trade payables - total outstanding dues of creditors other than micro enterprises"}
    names = {row[0]: longer.get(row[0], row[0]) if letters is str else letters(row[0]) for row in [*INCOME, *LINES]}
    lines = [[_wrapped(names[row[0]], 90, 8), *row[1:]] if len(row) > 1 else row for row in [*INCOME, *LINES]]
    headings = ["Particulars", "Note", "As at\n31 March\n2025", "As at\n31 March\n2024"]
    rows = [*ACCOUNTS[:2], headings, *_with(1, [*range(3, 40)], lines)]
    look = Look(columns=((60, LEFT), (170, CENTRE), (240, RIGHT), (300, RIGHT)), beside=beside, size=8, padding=padding)
    read = read_file(pdf(tmp_path, rows, look=look))
    assert (_differences(read), read.periods) == ({}, ["As at 31 March 2024", "As at 31 March 2025"])


@pytest.mark.parametrize(("headings", "place", "cells", "look"), [
    pytest.param(["Particulars", "Note", "FY25", "FY24"], 1, [*range(3, 40)], NOTED, id="notes"),
    pytest.param(["Particulars", "Note", "FY25", "FY24"], 1, ["3", "4(a)", "", "5.1", *["", 6] * 20], NOTED, id="notes with letters and gaps"),
    pytest.param(["Particulars", "Note No.", "FY25", "FY24"], 1, [*range(3, 40)], NOTED, id="numbers of notes"),
    pytest.param(["S.No", "Particulars", "FY25", "FY24"], 0, [*range(1, 40)],
                 Look(columns=((50, LEFT), (80, LEFT), (400, RIGHT), (500, RIGHT))), id="numbered lines"),
    pytest.param(["Particulars", "", "FY25", "FY24"], 1, ["$", *[""] * 8, "$"] * 4,
                 Look(columns=((60, LEFT), (340, LEFT), (400, RIGHT), (500, RIGHT))), id="a currency sign apart"),
])
def test_columns_beside_the_amounts(tmp_path: Path, headings: list[str], place: int, cells: list, look: Look) -> None:
    read = read_file(pdf(tmp_path, [*ACCOUNTS[:2], headings, *_with(place, cells, [*INCOME, *LINES])], look=look))
    assert (_differences(read), read.periods) == ({}, ["FY24", "FY25"])


def test_wide_dates_above_small_amounts_beside_the_notes(tmp_path: Path) -> None:
    """Of "December 31, 2025" only the year stands above the amounts, and the rest is closer to the notes."""
    small = [[row[0], *(round(amount / 100) for amount in row[1:])] if len(row) > 1 else row for row in [*INCOME, *LINES]]
    look = Look(columns=((60, LEFT), (262, CENTRE), (360, RIGHT), (450, RIGHT)))
    rows = [*ACCOUNTS[:2], ["", "Note", "December 31, 2025", "December 31, 2024"], *_with(1, [*range(3, 40)], small)]
    read = read_file(pdf(tmp_path, rows, look=look))
    assert (read.revenue, read.total_assets, read.periods) == ([131, 148], [78, 88], ["December 31, 2024", "December 31, 2025"])


def test_a_heading_over_two_years(tmp_path: Path) -> None:
    look = Look(columns=((60, LEFT), (400, RIGHT), (500, RIGHT), (425, CENTRE)))
    rows = [*ACCOUNTS[:2], ["", "", "", "For the year ended"], ["Particulars", "31 March 2025", "31 March 2024"], *INCOME, *LINES]
    read = read_file(pdf(tmp_path, rows, look=look))
    assert (_differences(read), read.periods) == ({}, ["31 March 2024", "31 March 2025"])


@pytest.mark.parametrize(("headings", "gap"), [
    pytest.param(["Particulars", "Note", "As at 31 March 2025", "As at 31 March 2024"], 3, id="years"),
    pytest.param(["Particulars", "Note No.", "Rupees", "Rupees"], 3, id="the same words"),
])
def test_headings_with_no_more_than_a_blank_between_them(tmp_path: Path, headings: list[str], gap: float) -> None:
    """Printed in one go, "As at 31 March 2025 As at 31 March 2024" looks like one text."""
    size, edges = 9, [60.0, 230.0]
    for heading in headings[2:]:
        edges.append(edges[-1] + pymupdf.get_text_length(heading, fontsize=size) + gap)
    look = Look(columns=((60, LEFT), (230, RIGHT), *((edge, RIGHT) for edge in edges[2:])), size=size)
    read = read_file(pdf(tmp_path, [*ACCOUNTS[:2], headings, *_with(1, [*range(3, 40)], [*INCOME, *LINES])], look=look))
    assert [read.revenue, read.total_assets] == ([[13100, 14800], [7840, 8750]] if "2025" in headings[2] else [[14800, 13100], [8750, 7840]])


def test_a_currency_sign_close_to_the_longest_name(tmp_path: Path) -> None:
    longest = max(pymupdf.get_text_length(row[0], fontsize=9) for row in [*INCOME, *LINES])
    look = Look(columns=((60, LEFT), (60 + longest + 3, LEFT), (340, LEFT)))
    rows = [[row[0], *(f"$ {amount:,}" for amount in row[1:])] if len(row) > 1 else row for row in [*INCOME, *LINES]]
    read = read_file(pdf(tmp_path, [*ACCOUNTS[:3], *rows], look=look))
    assert _differences(read) == {}


@pytest.mark.parametrize("padding", [0, 4])
@pytest.mark.parametrize("wraps", [True, False])
def test_the_name_of_a_group_is_not_a_part_of_the_line_below(tmp_path: Path, padding: float, wraps: bool) -> None:
    """The first line is the longest name in the table, so the next word would not fit beside it."""
    sales = [["Revenue From Contracts With Customers In All Countries"], ["Domestic", 9000, 8000], ["Exports", 5800, 5100], ["Total Revenue", 14800, 13100]]
    lines = [["Property, plant and\nequipment", 4200, 3900] if wraps and row[0].startswith("Property") else row for row in LINES]
    read = read_file(pdf(tmp_path, [*ACCOUNTS[:3], *sales, *INCOME[1:], *lines], look=Look(padding=padding)))
    assert _differences(read) == {}


@pytest.mark.parametrize("beside", [0, 1])
@pytest.mark.parametrize("broken", [
    pytest.param({"Cash and cash equivalents": "Cash and Cash\nEquivalents", "Cost of materials consumed": "Cost of materials\nconsumed"}, id="two names"),
    pytest.param({"Cash and cash equivalents": "Cash and Cash\nEquivalents"}, id="only one"),
])
def test_a_name_broken_by_hand_though_there_was_room(tmp_path: Path, broken: dict[str, str], beside: float) -> None:
    rows = [[broken.get(row[0], row[0]), *row[1:]] for row in [*INCOME, *LINES]]
    read = read_file(pdf(tmp_path, [*ACCOUNTS[:3], *rows], look=Look(padding=4, beside=beside)))
    assert _differences(read) == {}


def test_a_title_above_the_amounts_is_not_a_heading(tmp_path: Path) -> None:
    look = Look(columns=(*YEARS_APART, (400, CENTRE)))
    rows = [["", "", "", "Projected and past accounts"], ["", "", "", "Balance sheet as at 31 March 2025"], *ACCOUNTS[1:]]
    read = read_file(pdf(tmp_path, rows, look=look))
    assert (_differences(read), read.periods, read.history_notes) == ({}, ["FY24", "FY25"], [])


def test_dots_printed_in_one_go_with_the_name_and_the_amount(tmp_path: Path) -> None:
    def filled(name: str, amount: int) -> str:
        dots = (340 - pymupdf.get_text_length(f"{name}{amount:,}", fontsize=9)) / pymupdf.get_text_length(".", fontsize=9)
        return f"{name}{'.' * int(dots)}{amount:,}"

    rows = [[filled(*row[:2]), "", row[2]] if len(row) > 1 else row for row in [*INCOME, *LINES]]
    assert _differences(read_file(pdf(tmp_path, [*ACCOUNTS[:3], *rows]))) == {}


def test_two_amounts_with_a_currency_sign_printed_in_one_go(tmp_path: Path) -> None:
    rows = [[row[0], f"$ {row[1]:,} $ {row[2]:,}"] if len(row) > 1 else row for row in [*INCOME, *LINES]]
    read = read_file(pdf(tmp_path, [*ACCOUNTS[:2], ["Particulars", "FY25 FY24"], *rows]))
    assert _differences(read) == {}


@pytest.mark.parametrize(("lines", "expected"), [
    pytest.param([["Loans to related", "-", "-"], ["parties"]], ["Loans to related parties", "-", "-"], id="a name over two lines without amounts"),
    pytest.param([["1 Loans given to all"], ["related parties", 30, 25]], ["1 Loans given to all related parties", "30", "25"],
                 id="a name over two lines with its number"),
    pytest.param([["Loans", "(          30          )", "(          25          )"]], ["Loans", "( 30 )", "( 25 )"], id="a bracket far from its amount"),
    pytest.param([["Loans to Ravi in 2025", 30, 25]], ["Loans to Ravi in 2025", "30", "25"], id="a year in the name"),
])
def test_a_line_comes_out_whole(tmp_path: Path, lines: list[list], expected: list[str]) -> None:
    look = Look(columns=((60, LEFT), (200, RIGHT), (290, RIGHT)), padding=0, size=8)
    rows = [["Particulars", "FY25", "FY24"], ["Cash and bank balances", 640, 520], *lines, ["Trade receivables", 2100, 1850], ["Loans", 1200, 1300]]
    assert _cells(pdf(tmp_path, rows, look=look)) == [
        rows[0], ["Cash and bank balances", "640", "520"], expected, ["Trade receivables", "2,100", "1,850"], ["Loans", "1,200", "1,300"]]


def test_a_name_over_two_lines_beside_the_number_of_its_line(tmp_path: Path) -> None:
    look = Look(columns=((60, LEFT), (80, LEFT), (220, RIGHT), (310, RIGHT)), padding=0, size=8)
    rows = [["S.No", "Particulars", "FY25", "FY24"], ["1", "Cash and bank balances", 640, 520], ["2", "Loans given to all"], ["", "related parties", 30, 25],
            ["3", "Trade receivables", 2100, 1850]]
    assert _cells(pdf(tmp_path, rows, look=look))[2:4] == [["2", "Loans given to all related parties", "30", "25"], ["3", "Trade receivables", "2,100", "1,850"]]


def test_the_name_of_a_group_printed_close_to_its_first_line(tmp_path: Path) -> None:
    path, group = tmp_path / "accounts.pdf", "Current assets"
    with pymupdf.open() as document:
        page, top = document.new_page(), 40.0
        for cells in [["Particulars", "FY25", "FY24"], ["Plant", 4200, 3900], [group], ["Stock", 1350, 1200], ["Loans given by the company", 30, 25],
                      ["Debtors", 2100, 1850]]:
            top = draw_line(page, top, cells, Look(padding=1 if cells == [group] else 6))
        document.save(path)
    assert [row[0] for row in _cells(path)] == ["Particulars", "Plant", group, "Stock", "Loans given by the company", "Debtors"]


def test_a_group_that_ends_with_a_colon_is_not_a_part_of_the_line_below(tmp_path: Path) -> None:
    look = Look(columns=((60, LEFT), (300, RIGHT), (390, RIGHT)), padding=0)
    rows = [["Particulars", "FY25", "FY24"], ["Cost of materials consumed in all of our factories:"], ["Flour", 5000, 4500], ["Loans to and advances"],
            ["to suppliers", 30, 25]]
    assert [row[0] for row in _cells(pdf(tmp_path, rows, look=look))[1:3]] == ["Cost of materials consumed in all of our factories:", "Flour"]


def test_names_in_small_letters_do_not_go_on_from_the_line_above(tmp_path: Path) -> None:
    rows = [["particulars", "FY25", "FY24"], ["current assets"], ["inventories", 1350, 1200], ["other loans"], ["loans to staff", 30, 25],
            ["trade receivables", 2100, 1850]]
    assert [row[0] for row in _cells(pdf(tmp_path, rows))] == [row[0] for row in rows]


@pytest.mark.parametrize("beside", [0, 0.5, 1])
@pytest.mark.parametrize("headings", [
    ("Year ended\n31 March\n2025", "Previous year\n(31 March 2024)"), ("Year\nended\n31 March\n2025", "31 March\n2024"),
    ("As at 31 March\n2025", "As at\n31 March\n2024"),
    ("2024-25\n(Audited)", "2023-24"), ("FY25\n(Audited)", "FY24"), ("FY25", "FY24\n(Restated)"),
])
def test_headings_with_more_lines_above_one_year_than_above_the_other(tmp_path: Path, headings: tuple[str, str], beside: float) -> None:
    rows = [*ACCOUNTS[:2], ["Particulars", *headings], *INCOME, *LINES]
    read = read_file(pdf(tmp_path, rows, look=Look(beside=beside)))
    assert (_differences(read), list(map(year_end, read.periods))) == ({}, [2024, 2025])


def test_an_amount_close_to_the_next_name(tmp_path: Path) -> None:
    """With liabilities on the left and assets on the right, the amount of one ends where the name of the other begins."""
    look = Look(columns=((60, LEFT), (240, RIGHT), (242, LEFT), (430, RIGHT)))
    rows = [[*owed[:2], *asset[:2]] for owed, asset in zip(OWED_LINES, ASSET_LINES) if len(owed) > 1 < len(asset)]
    read = _cells(pdf(tmp_path, [["Liabilities", "Amount", "Assets", "Amount"], *rows], look=look))
    assert read[1:] == [[row[0], f"{row[1]:,}", row[2], f"{row[3]:,}"] for row in rows]


def test_the_number_of_the_only_page_is_not_a_column(tmp_path: Path) -> None:
    path = pdf(tmp_path, [*ACCOUNTS, ["", "", "", 7]], look=Look(columns=(*YEARS_APART, (300, CENTRE))))
    assert _cells(path)[0] == ["Particulars", "FY25", "FY24"]


@pytest.mark.parametrize(("above", "heading"), [
    pytest.param([["", "As at 31 March 2025"]], "As at 31 March 2025", id="a year alone"),
    pytest.param([["", "Balance sheet"], ["", "Amount"]], "Amount", id="a title above the only column"),
    pytest.param([["", "Sunrise Agro"], ["Particulars", "FY25"]], "FY25", id="a title above the heading"),
    pytest.param([["", "Balance sheet as at March 31, 2025"], ["", "Amount"]], "Amount", id="a title with a date"),
])
def test_what_stands_above_the_only_column_of_amounts(tmp_path: Path, above: list[list[str]], heading: str) -> None:
    table = read_pdf(pdf(tmp_path, [*above, *(row[:2] for row in LINES)]))[0]
    assert table.columns[1] == heading


@pytest.mark.parametrize("title", ["Statement of the accounts for the year ended 31 March 2025", "Accounts of the company as at 31 March 2025"])
def test_a_year_that_ends_a_title_above_the_amounts_is_not_an_amount(tmp_path: Path, title: str) -> None:
    edge = 60 + pymupdf.get_text_length(title, fontsize=9)
    path = pdf(tmp_path, [[title], *INCOME, *LINES], look=Look(columns=((60, LEFT), (edge, RIGHT), (edge + 80, RIGHT))))
    assert _cells(path)[1:3] == [[title, "", ""], ["Revenue from operations", "14,800", "13,100"]]


def test_a_long_heading_that_reaches_over_the_names(tmp_path: Path) -> None:
    headings = ["Particulars", "For the year ended 31 March 2025", "For the year ended 31 March 2024"]
    look = Look(columns=((60, LEFT), (300, RIGHT), (450, RIGHT)))
    assert _cells(pdf(tmp_path, [headings, *INCOME, *LINES], look=look))[0] == headings


def test_dots_and_dashes_between_the_columns(tmp_path: Path) -> None:
    rows = [[f"{row[0]} {'.' * (60 - len(row[0]))}", *row[1:]] if len(row) > 1 else row for row in ACCOUNTS[3:]]
    read = read_file(pdf(tmp_path, [*ACCOUNTS[:3], ["-" * 100], *rows, ["", "-------", "-------"], ["=" * 60]]))
    assert _differences(read) == {}


@pytest.mark.parametrize(("line", "expected"), [
    pytest.param(["Profit for the year", "(840)", "(560)"], [-560, -840], id="brackets"),
    pytest.param(["Profit for the year", "( 840 )", "( 560 )"], [-560, -840], id="brackets apart"),
    pytest.param(["Profit for the year", "-840", "- 560"], [-560, -840], id="minus"),
    pytest.param(["Profit for the year", "-           840", "-           560"], [-560, -840], id="minus apart"),
    pytest.param(["Profit for the year", "840", "-"], [None, 840], id="a dash for no amount"),
    pytest.param(["Profit for the year", "-", "560"], [560, None], id="a dash for no amount in the first year"),
    pytest.param(["Profit for the year", "$         840", "$         560"], [560, 840], id="a currency sign at the left of the column"),
    pytest.param(["Profit for the year", "Rs. 840", "\u00a3 560"], [560, 840], id="a currency sign beside the amount"),
])
def test_signs_beside_an_amount(tmp_path: Path, line: list[str], expected: list) -> None:
    rows = [line if row[0] == line[0] else row for row in ACCOUNTS]
    read = read_file(pdf(tmp_path, rows))
    assert (read.pat, list(_differences(read))) == (expected, ["pat"] if expected != FIGURES["pat"] else [])


@pytest.mark.parametrize("pages", [
    pytest.param([PL, BS], id="income first"),
    pytest.param([BS, PL], id="balance sheet first"),
    pytest.param([COVER, [["Contents"], ["Balance sheet", 3], ["Statement of profit and loss", 4], ["Notes", 5]], BS, PL, CF, NOTES], id="a full set"),
    pytest.param([NOTES, CF, PL, BS], id="notes first"),
    pytest.param([[*PL, [], *BS]], id="both on one page"),
])
def test_statements_on_their_own_pages(tmp_path: Path, pages: list[list[list]]) -> None:
    read = read_file(pdf(tmp_path, *pages, look=WIDE))
    assert (_differences(read), read.unit) == ({}, "Lakhs")


@pytest.mark.parametrize("numbered", [
    pytest.param(lambda number: [f"{number}"], id="alone"),
    pytest.param(lambda number: ["Annual Report 2024-25", "", f"{number}"], id="beside the name of the report"),
    pytest.param(lambda number: ["Annual Report 2024-25", "", f"{number}"] if number % 2 else [f"{number}", "", "Annual Report 2024-25"],
                 id="on the outer side"),
    pytest.param(lambda number: ["", f"Page {number} of 120"], id="with the number of pages"),
])
@pytest.mark.parametrize("at_the_top", [True, False])
def test_page_numbers_are_not_amounts(tmp_path: Path, numbered: Callable[[int], list[str]], at_the_top: bool) -> None:
    """The contents page names the lines of the accounts, and its page numbers rise from line to line."""
    pages = [[["Contents"], *PAGES], BS, PL, NOTES]
    with_numbers = [[numbered(place), *page] if at_the_top else [*page, numbered(place)] for place, page in enumerate(pages, start=52)]
    read = read_file(pdf(tmp_path, *with_numbers, look=WIDE))
    assert (_differences(read), read.unit) == ({}, "Lakhs")


@pytest.mark.parametrize("first", [0, 1, 2])
def test_small_amounts_stay_when_the_page_numbers_begin_after_the_cover(tmp_path: Path, first: int) -> None:
    """Other income is 120 and 100: numbers as small as those of pages, and without a comma."""
    pages = [*[COVER] * first, *([*page, [f"{number}"]] for number, page in enumerate([PL, BS, NOTES], start=1))]
    assert _differences(read_file(pdf(tmp_path, *pages, look=WIDE))) == {}


def test_a_small_amount_at_the_end_of_two_pages_is_kept(tmp_path: Path) -> None:
    def first_year(rows: list[list]) -> list[list]:
        return [row[:2] for row in rows]

    flows = [*(row for row in CF if row[:1] != ["Profit before tax"]), ["Profit for the year", 840]]
    read = read_file(pdf(tmp_path, first_year(PL), first_year(flows), first_year(BS), look=WIDE))
    assert (read.pat, read.total_assets) == ([840], [8750])


@pytest.mark.parametrize("points", [pytest.param((255, 345), id="below the notes and between the years"), pytest.param((383, 413), id="both below one year")])
def test_two_tables_on_a_page_with_columns_in_other_places(tmp_path: Path, points: tuple[float, float]) -> None:
    wide = Look(columns=((60, LEFT), (250, RIGHT), (400, RIGHT), (550, RIGHT)), size=8, padding=1)
    narrow = Look(columns=((60, LEFT), *((point, RIGHT) for point in points)), size=8, padding=1)
    income, balances = _with(1, ["Note", *range(3, 40)], PL), [["Particulars", "FY25", "FY24"] if "Particulars" in row else row for row in BS]
    path = tmp_path / "accounts.pdf"
    with pymupdf.open() as document:
        page, top = document.new_page(), 40.0
        for rows, look in ((income, wide), (balances, narrow)):
            for cells in rows:
                top = draw_line(page, top, cells, look)
        document.save(path)
    assert _differences(read_file(path)) == {}


@pytest.mark.parametrize("above", [
    pytest.param([], id="without headings"),
    pytest.param([["Particulars", "FY25", "FY24"]], id="with the headings again"),
    pytest.param(ACCOUNTS[:3], id="with the titles again"),
    pytest.param([["Accounts (Contd.)"], ["Particulars", "FY25", "FY24"]], id="with a title that says so"),
    pytest.param([["Balance sheet for FY25 (Contd.)"], ["Particulars", "FY25", "FY24"]], id="with the title of a statement that says so"),
])
@pytest.mark.parametrize("end", [6, 15, 20])
def test_a_table_that_goes_on_to_the_next_page(tmp_path: Path, above: list[list], end: int) -> None:
    read = read_file(pdf(tmp_path, [*ACCOUNTS[:end], ["", "", "Page 1 of 2"]], [*above, *ACCOUNTS[end:], ["", "", "Page 2 of 2"]]))
    assert (_differences(read), read.periods) == ({}, ["FY24", "FY25"])


@pytest.mark.parametrize("page", [
    pytest.param([["Notes to the accounts"], ["Cost of materials consumed", 900, 800], ["Total assets", 10, 20]], id="notes"),
    pytest.param([["Particulars", "FY23", "FY22"], ["Total assets", 10, 20]], id="other years"),
    pytest.param([["Sales by region", "", "", "", ""], ["North", "", "", 9000, 1], ["Total assets", "", "", 10, 2]], id="other columns"),
])
def test_a_page_with_a_table_of_its_own_does_not_go_on_with_the_one_before(tmp_path: Path, page: list[list]) -> None:
    path = pdf(tmp_path, ACCOUNTS, page, look=Look(columns=(*YEARS_APART, (300, RIGHT), (560, RIGHT))))
    assert [table.attrs["sheet"] for table in read_pdf(path)] == ["page 1", "page 2"]
    assert _differences(read_file(path)) == {}


def test_a_page_of_amounts_that_belongs_to_nothing_is_not_put_beside_the_accounts(tmp_path: Path) -> None:
    amounts = [["", 10 + place, 20 + place] for place in range(12)]
    path = pdf(tmp_path, ACCOUNTS, amounts, looks=[Look(), Look(padding=9)])
    assert _cells(path)[0] == ["Particulars", "FY25", "FY24"]
    assert _differences(read_file(path)) == {}


def _pages_of_a_wide_sheet(rows: list[list], width: int, height: int, over_first: bool) -> list[list[list]]:
    """How Excel prints a sheet that is too wide and too long for a page: the columns that do not fit follow on pages of their own."""
    filled = [[*row, *[""] * (3 - len(row))] for row in rows]
    down = [filled[start:start + height] for start in range(0, len(filled), height)]
    left, right = [[row[:width] for row in part] for part in down], [[row[width:] for row in part] for part in down]
    return [page for pair in zip(left, right) for page in pair] if over_first else [*left, *right]


@pytest.mark.parametrize(("width", "height", "over_first"), [(2, 99, False), (2, 15, False), (2, 15, True), (1, 99, False)])
def test_columns_that_excel_prints_on_a_page_of_their_own(tmp_path: Path, width: int, height: int, over_first: bool) -> None:
    pages = _pages_of_a_wide_sheet(ACCOUNTS, width, height, over_first)
    left, right = Look(), Look(columns=((100, RIGHT), (200, RIGHT)))
    looks = [left, right] * 2 if over_first else [*[left] * (len(pages) // 2), *[right] * (len(pages) // 2)]
    read = read_file(pdf(tmp_path, *pages, looks=looks))
    assert (_differences(read), read.periods) == ({}, ["FY24", "FY25"])


def test_the_columns_of_two_wide_sheets_are_not_mixed(tmp_path: Path) -> None:
    pages = [page for sheet in (PL, BS) for page in _pages_of_a_wide_sheet(sheet, 2, 99, False)]
    looks = [Look(size=8), Look(size=8, columns=((250, RIGHT),))] * 2
    assert _differences(read_file(pdf(tmp_path, *pages, looks=looks))) == {}


@pytest.mark.parametrize("empty", [pytest.param([1], id="on the left"), pytest.param([2], id="in the middle"), pytest.param([3], id="on the right"),
                                   pytest.param([1, 2], id="two of three")])
@pytest.mark.parametrize("headings", [["FY26", "FY25", "FY24"], ["31 March 2026", "31 March 2025", "31 March 2024"],
                                      ["As at\n31 March\n2026", "As at\n31 March\n2025", "As at\n31 March\n2024"],
                                      ["March 31, 2026", "March 31, 2025", "March 31, 2024"]])
def test_a_year_without_amounts_keeps_its_column(tmp_path: Path, empty: list[int], headings: list[str]) -> None:
    """The amounts of one year must not come under the heading of the empty column beside them."""
    filled = [[row[0], row[1] + 900, *row[1:]] if len(row) > 1 else row for row in [*INCOME, *LINES]]
    table = [*ACCOUNTS[:2], ["Particulars", *headings], *(["" if place in empty else cell for place, cell in enumerate(row)] for row in filled)]
    in_excel = [[cell.replace("\n", " ") if isinstance(cell, str) else cell for cell in row] for row in table]
    look = Look(columns=((60, LEFT), (360, RIGHT), (450, RIGHT), (540, RIGHT)), size=8, padding=2)
    printed, sheet = read_file(pdf(tmp_path, table, look=look)), read_file(workbook(tmp_path, in_excel))
    assert (printed.periods, printed.revenue, printed.total_assets) == (sheet.periods, sheet.revenue, sheet.total_assets)


@pytest.mark.parametrize("years", [(2026, 2025, 2024), (2025, 2024, 2023), (2026, 2025)])
def test_a_year_without_amounts_close_to_the_heading_of_the_next(tmp_path: Path, years: tuple[int, ...]) -> None:
    headings = [f"Year ended 31 March {year}" for year in years]
    width = pymupdf.get_text_length(headings[0], fontsize=8) + 3
    amounts = {2025: 1, 2024: 2} if len(years) == 3 else {2025: 1}
    rows = [[row[0], *(row[amounts[year]] if year in amounts else "" for year in years)] if len(row) > 1 else row for row in [*INCOME, *LINES]]
    look = Look(columns=((60, LEFT), *((330 + place * width, RIGHT) for place in range(len(years)))), size=8)
    read = read_file(pdf(tmp_path, [*ACCOUNTS[:2], ["Particulars", *headings], *rows], look=look))
    assert read.periods == [f"Year ended 31 March {year}" for year in sorted(amounts)]
    assert read.revenue == [FIGURES["revenue"][year - 2024] for year in sorted(amounts)]


def test_a_page_with_the_same_headings_in_other_places_is_another_table(tmp_path: Path) -> None:
    """The amounts for FY25 on the second page stand where the first page has those for FY26."""
    headings = ["Particulars", "FY26", "FY25", "FY24"]
    balances = [["BS"], headings, *([row[0], row[1] + 900, *row[1:]] if len(row) > 1 else row for row in LINES)]
    income = [["PL"], headings, *_with(1, [""] * 40, INCOME)]
    looks = [Look(columns=((60, LEFT), *((point, RIGHT) for point in points)), size=8) for points in ((360, 450, 540), (270, 360, 450))]
    read = read_file(pdf(tmp_path, balances, income, looks=looks))
    assert (_differences(read), read.periods) == ({}, ["FY24", "FY25"])


@pytest.mark.parametrize("kinds", [("Standalone", "Consolidated"), ("Consolidated", "Standalone")])
def test_two_sets_of_accounts_with_the_same_headings_are_not_mixed(tmp_path: Path, kinds: tuple[str, str]) -> None:
    def accounts(kind: str, times: int) -> list[list[list]]:
        return [[["Sunrise Agro Foods"], [f"{kind} {title}"], ["Particulars", "FY25", "FY24"],
                 *([row[0], *(amount * times for amount in row[1:])] for row in rows)]
                for title, rows in (("statement of profit and loss", INCOME), ("balance sheet", LINES))]

    read = read_file(pdf(tmp_path, *accounts(kinds[0], 1), *accounts(kinds[1], 2), look=Look(size=8)))
    assert _differences(read, 1 if read.revenue == FIGURES["revenue"] else 2) == {}


def test_the_group_and_the_company_are_not_mixed(tmp_path: Path) -> None:
    def of(kind: str, times: int, statement: list[list]) -> list[list]:
        rows = [[cell * times if isinstance(cell, int) else cell for cell in row] for row in statement]
        return [rows[0], [f"{kind} {rows[1][0].lower()}"], *rows[2:]]

    pages = [of("Consolidated", 3, BS), of("Standalone", 1, BS), of("Standalone", 1, PL), of("Consolidated", 3, PL)]
    read = read_file(pdf(tmp_path, *pages, look=WIDE))
    assert _differences(read) == {}
    assert "more than one statement of income" in read.history_notes[0]


def test_a_note_says_which_page_was_read(tmp_path: Path) -> None:
    before = {"As at 31 March 2025": "As at 31 March 2023", "As at 31 March 2024": "As at 31 March 2022"}
    earlier = [[before.get(cell, cell) for cell in row] for row in BS]
    with pytest.raises(ValueError, match='The balance sheet "page 2" has the columns'):
        read_file(pdf(tmp_path, PL, earlier, look=WIDE))


def test_accounts_with_two_sides_are_refused(tmp_path: Path) -> None:
    sides = [[*owed[:2], *asset[:2]] for owed, asset in zip(OWED_LINES, ASSET_LINES)]
    look = Look(columns=((60, LEFT), (290, RIGHT), (310, LEFT), (530, RIGHT)))
    with pytest.raises(ValueError, match="(?i)revenue|sales"):
        read_accounts(pdf(tmp_path, [["Balance sheet as at 31 March 2025 (Rs. in lakhs)"], ["Liabilities", "Amount", "Assets", "Amount"], *sides], look=look))


def test_a_sentence_beside_the_accounts_changes_nothing(tmp_path: Path) -> None:
    said = [["As per our report of even date. Revenue rose by 12 per cent to 14,900 in 2025 and to 13,000 in 2024, and total assets were 9,100."], ["7"]]
    assert _differences(read_file(pdf(tmp_path, [*ACCOUNTS, *said], look=Look(padding=2)))) == {}


def test_a_stamp_across_the_page_is_left_out(tmp_path: Path) -> None:
    path = pdf(tmp_path, ACCOUNTS)
    with pymupdf.open(path) as document:
        document[0].insert_text((300, 60), "DRAFT 99,999 COPY 77,777", rotate=270, fontsize=20)
        document.save(tmp_path / "stamped.pdf")
    assert "DRAFT" not in str(_cells(tmp_path / "stamped.pdf"))
    assert _differences(read_file(tmp_path / "stamped.pdf")) == {}


def test_a_long_report_is_read_quickly(tmp_path: Path) -> None:
    """The table finder of the PDF library took about a second for each page here and eleven on the website."""
    path = pdf(tmp_path, *[BS, PL, *[NOTES] * 38], look=WIDE)
    start = time.perf_counter()
    read = read_file(path)
    assert (_differences(read), time.perf_counter() - start < 15) == ({}, True)


def test_a_locked_pdf_is_refused(tmp_path: Path) -> None:
    with pymupdf.open(pdf(tmp_path, ACCOUNTS)) as document:
        document.save(tmp_path / "locked.pdf", encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="made-up", owner_pw="made-up")
    with pytest.raises(ValueError, match="password-protected"):
        read_file(tmp_path / "locked.pdf")


@pytest.mark.parametrize("stamp", ["", "Scanned by a phone"])
def test_a_scanned_pdf_is_refused(tmp_path: Path, stamp: str) -> None:
    with pymupdf.open(pdf(tmp_path, ACCOUNTS)) as document, pymupdf.open() as scan:
        page = scan.new_page()
        page.insert_image(page.rect, pixmap=document[0].get_pixmap(dpi=40))
        page.insert_text((60, 800), stamp)
        scan.save(tmp_path / "scan.pdf")
    with pytest.raises(ValueError, match="Scanned or image-only PDF"):
        read_file(tmp_path / "scan.pdf")


def test_a_pdf_without_amounts_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="No financial tables found in PDF: accounts.pdf"):
        read_file(pdf(tmp_path, [["Sunrise Agro Foods Private Limited"], ["The accounts will follow by post."]]))
