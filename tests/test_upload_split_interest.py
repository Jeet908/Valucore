"""Interest that a file gives on several lines, such as "Finance costs" and "Interest on lease liabilities": all of it counts, and none of it twice."""
from __future__ import annotations

from pathlib import Path
from typing import Any, List

import pandas as pd
import pytest

from src.engine.orchestrator import ModelOrchestrator
from src.ingestion.ingester import UniversalIngester
from src.ingestion.normalizer import NormalizedFinancials, fields_named
from tests.made_files import FORMATS, read_file

SALES = [["Revenue from operations", 1000, 1100], ["Cost of goods sold", 600, 660], ["Employee costs", 200, 220]]
EBITDA, WEAR = ["EBITDA", 200, 220], ["Depreciation and amortisation expense", 50, 52]
BEFORE_TAX, AFTER_TAX = ["Profit before tax", 135, 152], [["Tax expense", 34, 38], ["Profit after tax", 101, 114]]
SHEET = [["Property, plant and equipment", 100, 110], ["Right-of-use assets", 150, 155], ["Cash and cash equivalents", 50, 60], ["Total assets", 500, 520],
         ["Borrowings", 50, 50], ["Lease liabilities", 160, 165], ["Total equity and liabilities", 500, 520]]
ALL, COSTS, LEASES = ["Finance costs", 15, 16], ["Finance costs", 5, 5], ["Interest on lease liabilities", 10, 11]
LOANS = ["Interest on bank loans", 5, 5]
LARGE_FIRST = [["Finance costs", 10, 11], ["Interest on lease liabilities", 5, 5]]  # the first could hold the second, so only the profit shows that it does not


def _rows(*interest: List[Any], ebitda: bool = False) -> List[List[Any]]:
    return [*SALES, *([EBITDA] if ebitda else []), WEAR, *interest, BEFORE_TAX, *AFTER_TAX, *SHEET]


def _table(rows: List[List[Any]]) -> NormalizedFinancials:
    return UniversalIngester().ingest_dataframe(pd.DataFrame(rows, columns=["Particulars", "FY24", "FY25"]))


def _interest(*lines: List[Any], ebitda: bool = False) -> List[Any]:
    return _table(_rows(*lines, ebitda=ebitda)).interest


def _unchecked(*lines: List[Any]) -> List[Any]:
    """The interest read from a file that does not give the profit before tax, so nothing shows which reading is right."""
    return _table([*SALES, WEAR, *lines, *AFTER_TAX, *SHEET]).interest


@pytest.mark.parametrize("write", FORMATS)
def test_interest_on_two_lines_is_read_from_a_file(tmp_path: Path, write: Any) -> None:
    read = read_file(write(tmp_path, [["Particulars (Rs in lakhs)", "FY24", "FY25"], *_rows(COSTS, LEASES)]))
    assert (read.interest, read.depreciation, read.pbt) == ([15, 16], [50, 52], [135, 152])


@pytest.mark.parametrize("ebitda", [True, False])
@pytest.mark.parametrize("name", [
    "Interest on lease liabilities", "Interest on leases", "Lease interest", "Interest - lease liabilities", "Interest: lease liabilities", "Interest expense on lease liabilities", "Interest expense - leases",
    "Finance cost on lease liabilities", "Interest on loans from directors", "Interest to partners", "Term loan interest", "Other finance costs", "(b) Interest on lease liabilities",
])
def test_a_second_line_of_interest_is_added(name: str, ebitda: bool) -> None:
    more = [name, 10, 11]
    assert _interest(COSTS, more, ebitda=ebitda) == _interest(more, COSTS, ebitda=ebitda) == _interest(LOANS, more, ebitda=ebitda) == [15, 16]
    assert _unchecked(LOANS, more) == [15, 16]


def test_the_value_is_that_of_the_same_company_with_one_line() -> None:
    values = [ModelOrchestrator().run(_table(_rows(*lines)).model_dump())["Base"]["dcf_results"]["price_per_share"]
              for lines in ([ALL], [COSTS, LEASES], [LOANS, LEASES, ["Total finance costs", 15, 16]], [ALL, LEASES])]
    assert values == pytest.approx([values[0]] * 4)


def test_lines_with_other_costs_between_them_are_added() -> None:
    rows = [*SALES, LOANS, WEAR, LEASES, BEFORE_TAX, *AFTER_TAX, *SHEET]
    assert _table(rows).interest == [15, 16]
    # The interest on the leases and the rent happen to add up to the interest on the loans.
    assert _unchecked(["Interest on bank loans", 30, 31], ["Interest on lease liabilities", 10, 10], ["Rent", 20, 21]) == [40, 41]


def test_interest_with_a_minus_is_added() -> None:
    assert _interest(["Finance costs", -5, -5], ["Interest on lease liabilities", -10, -11]) == [15, 16]


@pytest.mark.parametrize("name", ["Total finance costs", "Total interest", "Finance costs", "Interest expense"])
def test_a_total_and_its_parts_count_once(name: str) -> None:
    total = [name, 15, 16]
    for read in (_interest, _unchecked):
        assert read(LOANS, LEASES, total) == read(total, LOANS, LEASES) == [15, 16]
        assert read(["Interest on bank loans", 4, 4], ["Bank charges", 1, 1], LEASES, total) == [15, 16]


def test_a_total_with_parts_that_do_not_name_interest_counts_once() -> None:
    parts = [["Interest on bank loans", 40, 40], ["Bank charges", 10, 10], ["Interest on lease liabilities", 100, 110]]
    assert _unchecked(*parts, ["Finance costs", 150, 160]) == [150, 160]
    lines = [["Interest on bank loans", 40, 40], ["Unwinding of discount", 13, 14], ["Interest on lease liabilities", 100, 110], ["Total finance costs", 153, 164]]
    assert _unchecked(*lines) == [153, 164]


@pytest.mark.parametrize("ebitda", [True, False])
def test_a_part_listed_again_is_not_added(ebitda: bool) -> None:
    assert _interest(ALL, LEASES, ebitda=ebitda) == _interest(LEASES, ALL, ebitda=ebitda) == [15, 16]
    assert _interest(["Finance costs", -15, -16], ["Interest on lease liabilities", -10, -11], ebitda=ebitda) == [15, 16]


def test_without_a_profit_to_check_the_general_line_is_the_whole() -> None:
    for name in ("Finance costs", "Interest expense", "Net finance costs", "Financial expenses", "Interest", "(a) Finance costs", "Interest expense, net"):
        assert _unchecked([name, 15, 16], LEASES) == [15, 16]


@pytest.mark.parametrize("name", ["Finance costs", "Interest expense", "Interest", "(a) Finance costs", "Financial expenses"])
def test_a_general_line_smaller_than_the_next_is_not_the_whole(name: str) -> None:
    assert _unchecked([name, 5, 5], LEASES) == [15, 16]
    assert _unchecked([name, -5, -5], ["Interest on lease liabilities", -10, -11]) == [15, 16]
    assert _unchecked([name, 12, 5], LEASES) == _unchecked([name, None, 5], ["Interest on lease liabilities", 22, 11]) == [22, 16]
    assert _unchecked([name, 8, 8], LOANS, ["Interest on vehicle loan", 4, 5]) == [17, 18]  # smaller than both together


def test_the_value_does_not_depend_on_a_cost_the_reader_does_not_know() -> None:
    sales = [SALES[0], SALES[1], ["Employee costs", 180, 200], ["Zakat", 20, 20]]
    values = [ModelOrchestrator().run(_table([*sales, WEAR, *lines, BEFORE_TAX, *AFTER_TAX, *SHEET]).model_dump())["Base"]["dcf_results"]["price_per_share"]
              for lines in ([ALL], [COSTS, LEASES], [LEASES, COSTS], [ALL, LEASES])]
    assert values == pytest.approx([values[0]] * 4)


def test_a_general_line_as_large_as_the_others_is_the_whole() -> None:
    assert _unchecked(["Finance costs", 10, 11], LEASES) == [10, 11]
    assert _unchecked(["Finance costs", 15.2, 16.1], LOANS, ["Interest on lease liabilities", 10.21, 11.11]) == [15.2, 16.1]
    assert _unchecked(["Finance costs", 12, 12], LEASES) == [12, 12]
    assert _unchecked(["Finance costs", 20, 10.2], ["Interest on lease liabilities", 5, 10.21]) == [20, 10.2]  # rounding in one year


@pytest.mark.parametrize("name", ["Net finance costs", "Finance costs (net)", "Interest expense, net"])
def test_a_net_line_may_be_smaller_than_a_part_of_it(name: str) -> None:
    assert _unchecked([name, 5, 5], LEASES) == [5, 5]


def test_the_operating_profit_shows_which_reading_is_right() -> None:
    one_off, ebit = ["Exceptional items", 7, 9], ["EBIT", 150, 168]
    for lines in ([COSTS, LEASES], LARGE_FIRST, [ALL, LEASES]):
        rows = [["Revenue from operations", 1000, 1100], one_off, ebit, *lines, BEFORE_TAX, *AFTER_TAX, *SHEET]
        assert _table(rows).interest == [15, 16]


def test_the_costs_show_which_reading_is_right() -> None:
    for sign in (1, -1):
        costs = [[name, sign * before, sign * now] for name, before, now in [["Cost of goods sold", 600, 660], ["Employee costs", 212, 233], WEAR]]
        for lines in ([COSTS, LEASES], LARGE_FIRST, [ALL, LEASES]):
            assert _table([SALES[0], ["Other income", 12, 13], *costs, *lines, BEFORE_TAX, *AFTER_TAX, *SHEET]).interest == [15, 16]


def test_a_profit_of_nothing_shows_it_as_well() -> None:
    rows = [["Revenue from operations", 1000, 1100], ["Cost of goods sold", 600, 660], ["Employee costs", 335, 372], WEAR, *LARGE_FIRST, ["Profit before tax", 0, 0], *SHEET]
    assert _table(rows).interest == [15, 16]


@pytest.mark.parametrize("ebitda", [True, False])
def test_depreciation_and_interest_may_both_be_split(ebitda: bool) -> None:
    wear = [["Depreciation and amortisation", 28, 30], ["Depreciation on right-of-use assets", 22, 22]]
    for lines in ([COSTS, LEASES], LARGE_FIRST, [ALL, LEASES], [ALL]):
        read = _table([*SALES, *([EBITDA] if ebitda else []), *wear, *lines, BEFORE_TAX, *AFTER_TAX, *SHEET])
        assert (read.depreciation, read.interest) == ([50, 52], [15, 16])


@pytest.mark.parametrize("name", [
    "Net finance costs", "Net interest expense", "Of which interest on lease liabilities", "Including interest on lease liabilities", "Interest capitalised",
    "Interest on lease liabilities included above",
    "Borrowing costs capitalised", "Thereof interest on lease liabilities",
    "Interest income", "Interest received", "Interest earned", "Interest from bank", "Interest on fixed deposits", "Interest accrued", "Interest rate", "Interest coverage",
])
def test_other_lines_with_interest_are_not_added(name: str) -> None:
    line = [name, 10, 11]
    assert _unchecked(ALL, line) == [15, 16]
    assert _unchecked(["Interest on bank loans", 15, 16], line) == [15, 16]


@pytest.mark.parametrize("name", [
    "Interest on fixed deposits", "Interest on bank deposits", "Interest on deposits with banks", "Interest on FDR", "Interest on FDs", "Interest on investments", "Interest on tax refund", "Interest on loans given",
    "Interest on loan to subsidiary", "Interest from bank", "Interest earned", "Interest subsidy",
    "Interest on deposits earned", "Interest on savings account", "Interest on savings bank account",
])
def test_interest_that_a_company_earns_is_not_a_cost(name: str) -> None:
    earned = [name, 8, 8]
    assert "interest" not in fields_named(name)
    assert _table([SALES[0], earned, *SALES[1:], WEAR, ALL, LEASES, *AFTER_TAX, *SHEET]).interest == [15, 16]
    assert _table([SALES[0], earned, *SALES[1:], WEAR, LOANS, LEASES, *AFTER_TAX, *SHEET]).interest == [15, 16]
    assert _table([SALES[0], earned, *SALES[1:], WEAR, *AFTER_TAX, *SHEET]).interest == [None, None]


@pytest.mark.parametrize("name", [
    "Finance costs", "Finance cost", "Finance expense", "Finance expenses", "Financial expenses", "Financial costs", "Financing costs", "Finance charges", "Net finance costs", "Interest", "Interest expense",
    "Interest charges", "Interest & finance charges", "Interest and bank charges", "Bank interest", "Loan interest", "Lease interest", "Interest to partners", "Interest - lease liabilities", "Interest: bank loans", "Interest expense, net", "Borrowing costs",
    "Interest on public deposits", "Interest on deposits from shareholders", "Interest on fixed deposits from the public", "Interest on loans from directors",
    "Finance / interest costs", "Interest paid to bank", "Total interest",
])
def test_names_of_interest(name: str) -> None:
    assert "interest" in fields_named(name)
    assert _interest([name, 15, 16]) == [15, 16]


@pytest.mark.parametrize("name", [
    "Interest bearing loans", "Interest-bearing borrowings", "Interest free loan", "Interest-free loan", "Non-controlling interests", "Minority interest", "Interests in associates", "Interest in joint venture", "Interest payable", "Interest accrued",
    "Interest receivable", "Interest rate swaps", "Interest revenue", "Net interest income", "Selling, administrative and financial expenses", "Profit before interest and tax", "Profit after interest", "Interest coverage ratio",
    "Equity interest", "Unsecured loans, interest free", "Interest and dividends", "Interest and other, net",
])
def test_names_that_are_not_those_of_interest(name: str) -> None:
    assert "interest" not in fields_named(name)


def test_interest_below_the_profit_is_not_added() -> None:
    flows = [["Net cash from operating activities", 160, 170], ["Interest paid", 14, 15], ["Interest on bank loans", 14, 15]]
    for lines in ([LOANS, LEASES], [["Interest on bank loans", 15, 16]]):
        assert _table([*_rows(*lines), *flows]).interest == [15, 16]
    assert _table([*SALES, WEAR, LOANS, LEASES, *AFTER_TAX, *SHEET, *flows]).interest == [15, 16]
    assert _table([*SALES, EBITDA, BEFORE_TAX, *AFTER_TAX, LOANS, *SHEET, *flows]).interest == [5, 5]
