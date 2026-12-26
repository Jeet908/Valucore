"""Income beside the sales, such as interest, dividends and gains on sales of assets: all of it counts as other income, and none of it twice."""
from __future__ import annotations

from pathlib import Path
from typing import Any, List

import pandas as pd
import pytest

from src.engine.orchestrator import ModelOrchestrator
from src.ingestion.ingester import UniversalIngester
from src.ingestion.normalizer import NormalizedFinancials, fields_named, is_operating_cost
from tests.made_files import FORMATS, read_file

SALES, WEAR, PAID = ["Revenue from operations", 1000, 1100], ["Depreciation", 50, 52], ["Finance costs", 15, 16]
SPENT = [["Cost of goods sold", 600, 660], ["Employee costs", 200, 220]]
COSTS = [*SPENT, WEAR, PAID]
BEFORE_TAX, AFTER_TAX = ["Profit before tax", 155, 174], [["Tax expense", 39, 44], ["Profit after tax", 116, 130]]
SHEET = [["Property, plant and equipment", 250, 265], ["Cash and cash equivalents", 50, 60], ["Total assets", 500, 520], ["Borrowings", 210, 215],
         ["Total equity and liabilities", 500, 520]]
END = [BEFORE_TAX, *AFTER_TAX, *SHEET]
ALL, REST = ["Other income", 20, 22], ["Other income", 7, 8]
INTEREST, DIVIDENDS, SUNDRY = ["Interest income", 8, 9], ["Dividend income", 5, 5], ["Miscellaneous income", 7, 8]
PARTS = [INTEREST, DIVIDENDS, SUNDRY]
# The first line could hold the second, so only the profit or the total income shows that it does not.
LARGE_FIRST, LARGE_COST_FIRST = [["Other income", 12, 13], INTEREST], [["Finance costs", 10, 11], ["Interest on lease liabilities", 5, 5]]
TOTAL_INCOME = ["Total income", 1020, 1122]
UNKNOWN_COST = ["Zakat", 3, 4]  # not known to the reader, so the costs it knows do not lead to the profit


def _table(rows: List[List[Any]]) -> NormalizedFinancials:
    return UniversalIngester().ingest_dataframe(pd.DataFrame(rows, columns=["Particulars", "FY24", "FY25"]))


def _read(*lines: List[Any]) -> List[Any]:
    return _table([SALES, *lines, *COSTS, *END]).other_income


def _unchecked(*lines: List[Any]) -> List[Any]:
    """The other income read from a file in which nothing shows which reading is right."""
    return _table([SALES, *lines, *COSTS, UNKNOWN_COST, ["Profit before tax", 152, 170], *AFTER_TAX, *SHEET]).other_income


def _value(rows: List[List[Any]]) -> float:
    return ModelOrchestrator().run(_table(rows).model_dump())["Base"]["dcf_results"]["price_per_share"]


@pytest.mark.parametrize("write", FORMATS)
def test_income_on_several_lines_is_read_from_a_file(tmp_path: Path, write: Any) -> None:
    read = read_file(write(tmp_path, [["Particulars (Rs in lakhs)", "FY24", "FY25"], SALES, *PARTS, *COSTS, *END]))
    assert (read.revenue, read.other_income, read.interest, read.pbt) == ([1000, 1100], [20, 22], [15, 16], [155, 174])


@pytest.mark.parametrize("lines", [
    pytest.param(PARTS, id="parts"),
    pytest.param([REST, INTEREST, DIVIDENDS], id="other income first, then two more"),
    pytest.param([INTEREST, DIVIDENDS, REST], id="two lines, then other income"),
    pytest.param([*PARTS, ["Total other income", 20, 22]], id="parts and their total"),
    pytest.param([ALL, *PARTS], id="total and its parts"),
    pytest.param([ALL, INTEREST], id="a part listed again"),
    pytest.param([["Interest on fixed deposits", 20, 22]], id="interest on deposits"),
    pytest.param([["Non-operating income", 20, 22]], id="non-operating income"),
    pytest.param([["Interest on tax refund", 20, 22]], id="interest on a tax refund"),
    pytest.param([["Interest income", 10, 11], ["Dividend income", 10, 11]], id="two lines with the same amounts"),
    pytest.param([["Interest income", 20, 22], ALL], id="one part and the total"),
    pytest.param([["Profit on sale of fixed assets", 8, 9], ["Foreign exchange gain", 5, 5], ["Liabilities written back", 7, 8]], id="gains"),
])
def test_the_value_is_that_of_the_same_company_with_one_line(lines: List[List[Any]]) -> None:
    assert _read(*lines) == [20, 22]
    assert _value([SALES, *lines, *COSTS, *END]) == pytest.approx(_value([SALES, ALL, *COSTS, *END]))


def test_income_above_the_sales_counts() -> None:
    assert _table([*PARTS, SALES, *COSTS, *END]).other_income == [20, 22]


def test_income_below_the_costs_counts() -> None:
    assert _table([SALES, *SPENT, WEAR, INTEREST, DIVIDENDS, PAID, SUNDRY, *END]).other_income == [20, 22]


@pytest.mark.parametrize("name", ["Total other income", "Other income", "Non-operating income", "Total indirect income"])
def test_a_total_and_its_parts_count_once(name: str) -> None:
    total = [name, 20, 22]
    assert _unchecked(*PARTS, total) == _unchecked(total, *PARTS) == [20, 22]
    assert _unchecked(["Interest income", 20, 22], total) == _unchecked(total, ["Interest income", 20, 22]) == [20, 22]


def test_a_total_with_parts_that_are_not_known_counts_once() -> None:
    assert _unchecked(INTEREST, ["Octroi refund", 12, 13], ALL) == [20, 22]
    assert _unchecked(INTEREST, ["Octroi refund", 1, 1], ["Total other income", 20, 22]) == [20, 22]


def test_the_total_income_shows_which_reading_is_right() -> None:
    assert _unchecked(REST, INTEREST, DIVIDENDS, TOTAL_INCOME) == [20, 22]
    assert _unchecked(*LARGE_FIRST, TOTAL_INCOME) == _unchecked(ALL, INTEREST, TOTAL_INCOME) == [20, 22]
    assert _unchecked(["Interest income", 1.25, 1.5], ["Dividend income", 0.5, 0.5], ["Total income", 1001.75, 1102]) == [1.75, 2]


def test_the_total_income_helps_to_find_the_interest() -> None:
    # Other income of 20 with interest of 15 gives the same profit as 15 with 10.
    read = _table([SALES, ["Other income", 15, 17], ["Dividend income", 5, 5], TOTAL_INCOME, *SPENT, WEAR, *LARGE_COST_FIRST, *END])
    assert (read.other_income, read.interest) == ([20, 22], [15, 16])


def test_a_profit_or_sales_that_hold_the_other_income_show_the_interest() -> None:
    assert _table([SALES, ALL, UNKNOWN_COST, ["EBITDA", 220, 242], WEAR, *LARGE_COST_FIRST, *END]).interest == [15, 16]
    assert _table([["Revenue", 1020, 1122], ["Of which other income", 20, 22], *SPENT, WEAR, *LARGE_COST_FIRST, *END]).interest == [15, 16]


def test_an_operating_profit_that_is_not_given_shows_nothing() -> None:
    # The other income less the first line of interest happens to be the profit.
    costs = [["Cost of goods sold", 600, 660], ["Employee costs", 340, 377], WEAR, ["Finance costs", 5, 5], ["Interest on lease liabilities", 10, 11]]
    assert _table([SALES, ["Other income", 160, 179], *costs, *END]).interest == [15, 16]


def test_sales_that_name_rent_are_not_other_income() -> None:
    read = _table([["Maintenance and rental income", 1000, 1100], INTEREST, *COSTS, *END])
    assert (read.revenue, read.other_income) == ([1000, 1100], [8, 9])


def test_the_costs_show_which_reading_is_right() -> None:
    minus = [[name, -before, -now] for name, before, now in COSTS]
    for costs in (COSTS, minus):
        for lines in ([REST, INTEREST, DIVIDENDS], LARGE_FIRST, [ALL, INTEREST]):
            assert _table([SALES, *lines, *costs, *END]).other_income == [20, 22]


def test_the_operating_profit_shows_which_reading_is_right() -> None:
    for profit in (["EBITDA", 200, 220], ["EBIT", 150, 168]):
        for lines in ([REST, INTEREST, DIVIDENDS], LARGE_FIRST, [ALL, INTEREST]):
            costs = [WEAR, PAID] if profit[0] == "EBITDA" else [PAID]
            assert _table([SALES, UNKNOWN_COST, profit, *lines, *costs, *END]).other_income == [20, 22]


def test_without_anything_to_check_the_general_line_is_the_whole() -> None:
    for name in ("Other income", "(a) Other income", "Other income (net)", "Other incomes", "Non-operating income", "Other non-operating income", "Indirect income"):
        assert _unchecked([name, 20, 22], INTEREST) == [20, 22]
    assert _unchecked(INTEREST, DIVIDENDS, REST) == _unchecked(*PARTS) == [20, 22]
    assert _unchecked(["Interest income", 10, 11], ["Dividend income", 10, 11]) == [20, 22]


def test_kinds_of_other_income_are_added() -> None:
    assert _unchecked(["Other income - interest", 8, 9], ["Other income - dividends", 5, 5], ["Other income - others", 7, 8]) == [20, 22]
    assert _unchecked(["Other income from investments", 13, 14], SUNDRY) == [20, 22]
    assert _unchecked(["Other income (refer note 27)", 20, 22], INTEREST) == [20, 22]


def test_a_general_line_smaller_than_the_next_is_not_the_whole() -> None:
    for name in ("Other income", "Other incomes", "Non-operating income", "Indirect income"):
        assert _unchecked([name, 7, 8], INTEREST, DIVIDENDS) == _unchecked([name, 7, 8], ["Interest income", 13, 14]) == [20, 22]
    for name in ("Other income (net)", "Other income (expense), net", "Other income/(loss)", "Other income/(expense)"):
        assert _unchecked([name, 7, 8], ["Interest income", 13, 14]) == [7, 8]


def test_a_loss_among_the_parts_does_not_show_that_a_line_is_extra() -> None:
    # Other income of 7 may well be 16 of one kind less a loss of 9.
    assert _unchecked(["Other income", 7, 8], ["Foreign exchange gain/(loss)", -9, -10]) == [7, 8]
    assert _unchecked(["Other income", 7, 8], ["Interest income", 12, 13], ["Foreign exchange gain/(loss)", -9, -10]) == [7, 8]


@pytest.mark.parametrize("name", ["Of which interest income", "Thereof dividend income", "Including interest income", "Interest income included above"])
def test_a_line_named_as_a_part_is_not_added(name: str) -> None:
    assert _unchecked(["Interest income", 20, 22], [name, 8, 9]) == [20, 22]


@pytest.mark.parametrize("profit", [["EBITDA", 200, 220], ["EBIT", 150, 168], None])
def test_with_other_income_the_profit_still_shows_the_interest(profit: Any) -> None:
    more = ["Interest on lease liabilities", 10, 11]
    for paid in ([["Finance costs", 5, 5], more], LARGE_COST_FIRST, [PAID, more]):
        above = [*SPENT, WEAR] if profit is None else [UNKNOWN_COST, *([profit, WEAR] if profit[0] == "EBITDA" else [profit])]
        read = _table([SALES, *above, *PARTS, *paid, *END])
        assert (read.other_income, read.interest) == ([20, 22], [15, 16])


@pytest.mark.parametrize("profit", [["EBITDA", 200, 220], None])
def test_other_income_as_large_as_a_line_of_interest_hides_nothing(profit: Any) -> None:
    paid = [["Finance costs", 5, 5], ["Interest on lease liabilities", 10, 11]]
    above = [*SPENT, WEAR] if profit is None else [UNKNOWN_COST, profit, WEAR]
    lease_first = _table([SALES, ["Other income", 10, 11], *above, *reversed(paid), ["Profit before tax", 145, 163], *AFTER_TAX, *SHEET])
    assert (lease_first.other_income, lease_first.interest) == ([10, 11], [15, 16])
    if profit is None:
        assert _table([SALES, ["Other income", 10, 11], *above, *paid, ["Profit before tax", 145, 163], *AFTER_TAX, *SHEET]).interest == [15, 16]


def test_all_three_may_be_split() -> None:
    wear = [["Depreciation and amortisation", 28, 30], ["Depreciation on right-of-use assets", 22, 22]]
    paid = [["Finance costs", 5, 5], ["Interest on lease liabilities", 10, 11]]
    for beside, charged in (([REST, INTEREST, DIVIDENDS], paid), (LARGE_FIRST, LARGE_COST_FIRST)):
        read = _table([SALES, *beside, *SPENT, *wear, *charged, *END])
        assert (read.other_income, read.depreciation, read.interest) == ([20, 22], [50, 52], [15, 16])


def test_income_that_is_taken_off_the_costs_is_still_income() -> None:
    assert _table([SALES, *COSTS, ["Finance income", -8, -9], ["Other income", -12, -13], *END]).other_income == [20, 22]
    assert _table([SALES, *COSTS, ["Other income", -20, -22], *END]).other_income == [20, 22]


@pytest.mark.parametrize("name", ["Profit/(loss) on sale of fixed assets", "Other income (expense), net", "Other income, net", "Other income/(expense)", "Gain (loss) on sale of investments"])
def test_a_loss_lowers_the_other_income(name: str) -> None:
    assert _unchecked(INTEREST, [name, -3, -4]) == [5, 5]
    assert _unchecked(INTEREST, [name, 3, -4]) == _unchecked(INTEREST, ["Foreign exchange gain", 3, -4]) == [11, 5]


def test_income_below_the_profit_is_not_added() -> None:
    flows = [["Profit before tax", 155, 174], ["Interest income", -8, -9], ["Dividend received", -5, -5], ["Profit on sale of fixed assets", -7, -8],
             ["Net cash from operating activities", 160, 170], ["Interest received", 8, 9], ["Dividends paid", 10, 12]]
    notes = [["Sale of products", 1000, 1100], ["Interest income", 8, 9]]
    read = _table([SALES, *PARTS, *COSTS, *END, *flows, *notes])
    assert (read.other_income, read.dividends) == ([20, 22], [10, 12])
    before_tax, after_tax = ["Profit before tax", 135, 152], [["Tax expense", 34, 38], ["Profit after tax", 101, 114]]
    assert _table([SALES, *COSTS, before_tax, *after_tax, *SHEET, *flows]).other_income == [None, None]


def test_income_below_a_profit_after_tax_is_not_added() -> None:
    assert _table([SALES, INTEREST, *COSTS, *AFTER_TAX, *SHEET, ["Interest received", 7, 7], ["Dividend received", 5, 5]]).other_income == [8, 9]


def test_a_summary_above_the_accounts_does_not_hide_the_income() -> None:
    summary = [["Revenue", 1000, 1100], ["Profit before tax", 155, 174], ["Profit after tax", 116, 130], ["Interest income", -8, -9]]
    assert _table([*summary, SALES, *PARTS, *COSTS, *END]).other_income == [20, 22]


def test_other_income_that_only_the_notes_give_counts() -> None:
    assert _table([SALES, *COSTS, *END, ["Interest income", 8, 9], ["Other income", 20, 22]]).other_income == [20, 22]


INCOME = [
    "Other income", "Total other income", "Other incomes", "(b) Other income", "Other income (net)", "Other income (expense), net", "Other income/(loss)", "Non-operating income", "Other non-operating income",
    "Indirect income", "Indirect incomes", "Miscellaneous income", "Misc. income", "Misc income", "Sundry income", "Sundry receipts", "Interest income", "Interest received", "Interest earned",
    "Interest on fixed deposits", "Interest on bank deposits", "Interest on deposits with banks", "Interest on FDR", "Interest on FDs", "Interest on savings account", "Interest on investments", "Interest on tax refund",
    "Interest on income tax refund", "Interest on loans given", "Interest on loan to subsidiary", "Interest from bank", "Bank interest received", "Interest and dividend income", "Interest and dividends", "Finance income",
    "Financial income", "Investment income", "Income from investments", "Income from mutual funds", "Dividend income", "Dividend received", "Dividends received", "Dividend from subsidiaries", "Rental income", "Rent received",
    "Rent income", "Lease income", "Profit on sale of fixed assets", "Net gain on sale of investments", "Gain on disposal of property, plant and equipment", "Profit/(loss) on sale of fixed assets", "(Loss)/profit on sale of assets",
    "Gain (loss) on sale of assets", "Foreign exchange gain", "Exchange gain (net)", "Exchange gain/(loss)", "Net gain on foreign currency transactions", "Fair value gain on investments", "Fair value gain on financial assets",
    "Liabilities written back",
    "Sundry balances written back", "Provisions no longer required written back", "Provision for doubtful debts written back", "Bad debts written back",
]


@pytest.mark.parametrize("name", INCOME)
def test_names_of_other_income(name: str) -> None:
    assert fields_named(name.lower()) == {"other_income"} and not is_operating_cost(name.lower())
    read = _table([SALES, [name, 20, 22], *COSTS, BEFORE_TAX, ["Income tax", 39, 44], *AFTER_TAX[1:], *SHEET])
    assert (read.revenue, read.other_income, read.ebit, read.tax, read.cash) == ([1000, 1100], [20, 22], [None, None], [39, 44], [50, 60])


@pytest.mark.parametrize("name", INCOME)
def test_a_total_that_holds_other_income_is_not_the_sales(name: str) -> None:
    for total in ("Total revenue", "Total income"):
        assert _table([["Sales", 1000, 1100], [name, 20, 22], [total, 1020, 1122], *COSTS, *END]).revenue == [1000, 1100]


@pytest.mark.parametrize("name", [
    "Other comprehensive income", "Total comprehensive income", "Interest income receivable", "Accrued interest income", "Tax on other income", "Profit from operations before other income", "Profit after other income",
    "Operating profit with other income", "Loss on sale of fixed assets", "(Profit)/loss on sale of fixed assets", "Loss/(profit) on sale of assets", "Exchange loss", "Exchange loss/(gain)", "Interest expense", "Interest (income)/expense",
    "Interest on loans received", "Interest on fixed deposits from the public", "Interest cost on investment loan", "Interest on income tax", "Dividend paid", "Dividends", "Dividend payable", "Final dividend", "Rent", "Rent paid",
    "Rent received in advance",
    "Income tax", "Income tax refund", "Fixed deposits", "Investments", "Savings account", "Miscellaneous expenses", "Total income", "Commission received", "Other operating income", "Export incentives",
    "Provision for tax written back", "Profit for the year", "Gross profit on sale of products", "Loss before other income", "Loss after other income",
    "Loss/profit on sale of assets", "Finance costs (net of interest income)", "Maintenance and rental income",
    "Fair value gains through other comprehensive income", "Other income % of sales", "Royalty income", "Revenue and other income",
])
def test_names_that_are_not_those_of_other_income(name: str) -> None:
    assert "other_income" not in fields_named(name.lower())
