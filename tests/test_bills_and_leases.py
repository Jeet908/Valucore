"""What a company owes its suppliers and for its leases, which accounts often give in several lines."""
from __future__ import annotations

from pathlib import Path

import pytest

from src.ingestion.normalizer import NormalizedFinancials, fields_named
from tests.made_files import FORMATS, read_file, workbook

INCOME = [["Particulars", "FY25", "FY24"], ["Revenue from operations", 9000, 8000], ["Cost of materials consumed", 5000, 4500],
          ["Employee benefits expense", 1000, 900], ["Other expenses", 800, 700], ["Finance costs", 100, 90], ["Profit before tax", 2100, 1810]]
ASSETS = [["Inventories", 1200, 1000], ["Total assets", 7000, 6000], ["Equity share capital", 500, 500], ["Other equity", 3000, 2400]]
END = [["Provisions", 60, 50], ["Total equity and liabilities", 7000, 6000]]


def _read(tmp_path: Path, *owed: list, write=workbook) -> NormalizedFinancials:
    return read_file(write(tmp_path, [*INCOME, *ASSETS, *owed, *END]))


# ---- Suppliers: small enterprises and the others ----

PAIRS = [
    ("(A) total outstanding dues of micro enterprises and small enterprises",
     "(B) total outstanding dues of creditors other than micro enterprises and small enterprises"),
    ("Dues of micro and small enterprises", "Dues other than micro and small enterprises"),
    ("(a) total outstanding dues of micro and small enterprises", "(b) total outstanding dues other than (a) above"),
    ("Trade payables - micro and small enterprises", "Trade payables - others"),
    ("- Micro, small and medium enterprises", "- Others"),
    ("Due to MSME", "Due to others"),
    ("MSME", "Other than MSME"),
    ("Payable to micro and small enterprises", "Payable to other suppliers"),
    ("Dues to small scale industrial undertakings", "Dues to others"),
]


@pytest.mark.parametrize("small, others", PAIRS)
@pytest.mark.parametrize("heading", [["Trade payables"], ["(ii) Trade Payables :-", "", ""]], ids=["heading", "numbered heading"])
def test_bills_of_small_and_of_other_suppliers_are_added_up(tmp_path: Path, small: str, others: str, heading: list) -> None:
    read = _read(tmp_path, ["Borrowings", 900, 800], heading, [small, 185, 100], [others, 1414, 1763])
    assert (read.payables, read.debt) == ([1863, 1599], [800, 900])
    assert read.other_liabilities == [6000 - 2900 - 800 - 1863, 7000 - 3500 - 900 - 1599]
    assert read.operating_costs == [1600, 1800]


@pytest.mark.parametrize("write", FORMATS)
@pytest.mark.parametrize("small, others", PAIRS[:3])
def test_bills_are_added_up_in_every_format(tmp_path: Path, small: str, others: str, write) -> None:
    assert _read(tmp_path, ["Trade payables", "", ""], [small, 185, 100], [others, 1414, 1763], write=write).payables == [1863, 1599]


@pytest.mark.parametrize("small, others", PAIRS)
@pytest.mark.parametrize("amounts, total", [((["-", "-"], [1414, 1763]), [1763, 1414]), (([185, 100], ["-", "-"]), [100, 185]),
                                            (([185, "-"], [1414, 1763]), [1763, 1599])], ids=["only others", "only small", "small in one year"])
def test_one_of_the_two_lines_may_have_no_amount(tmp_path: Path, small: str, others: str, amounts: tuple, total: list) -> None:
    assert _read(tmp_path, ["Trade payables"], [small, *amounts[0]], [others, *amounts[1]]).payables == total


def test_bills_that_are_due_later_count_as_well(tmp_path: Path) -> None:
    small, others = PAIRS[0]
    read = _read(tmp_path, ["Non-current liabilities"], ["Trade payables"], [small, 5, 4], [others, 20, 30], ["Current liabilities"], ["Trade payables"],
                 [small, 185, 100], [others, 1414, 1763])
    assert read.payables == [1897, 1624]


@pytest.mark.parametrize("owed", [
    [["Trade payables", 1599, 1863], ["Dues of micro and small enterprises", 185, 100], ["Dues of other creditors", 1414, 1763]],
    [["Trade payables", 1599, 1863], ["of which to micro and small enterprises", 185, 100]],
    [["Dues of micro and small enterprises", 185, 100], ["Dues of other creditors", 1414, 1763], ["Total trade payables", 1599, 1863]],
    [["Trade payables (including dues of micro and small enterprises)", 1599, 1863]],
    [["MSME", 185, 100], ["Sundry creditors", 1414, 1763], ["Trade payables", 1599, 1863]],
], ids=["total above", "one part below the total", "total below", "one line", "total below that does not say so"])
def test_the_total_and_its_parts_are_not_added_up(tmp_path: Path, owed: list[list]) -> None:
    assert _read(tmp_path, *owed).payables == [1863, 1599]


@pytest.mark.parametrize("first, second", [
    (["Sundry creditors - MSME", 185, 100], ["Sundry creditors - others", 1414, 1763]),
    (["MSME", 185, 100], ["Sundry creditors", 1414, 1763]),
    (["Creditors other than micro and small enterprises", 1414, 1763], ["Dues of micro and small enterprises", 185, 100]),
    (["Trade payables - others", 1414, 1763], ["Trade payables - MSME", 185, 100]),
    (["Others", 1414, 1763], ["MSME", 185, 100]),
    (["Sundry creditors - others", 1414, 1763], ["Sundry creditors - MSME", 185, 100]),
], ids=["creditors", "creditors without others", "others first by law", "others first", "only others first", "other creditors first"])
def test_other_names_and_the_other_order_are_added_up_too(tmp_path: Path, first: list, second: list) -> None:
    assert _read(tmp_path, ["Borrowings", 900, 800], ["Trade payables"], first, second).payables == [1863, 1599]


def test_a_total_that_says_so_counts_even_when_a_part_is_not_known(tmp_path: Path) -> None:
    read = _read(tmp_path, ["MSME", 185, 100], ["Others", 1414, 1763], ["Goods on their way", 30, 20], ["Total trade payables", 1629, 1883])
    assert read.payables == [1883, 1629]


def test_others_are_suppliers_only_beside_the_small_ones(tmp_path: Path) -> None:
    small, others = PAIRS[0]
    read = _read(tmp_path, ["Trade payables"], [small, 185, 100], [others, 1414, 1763], ["Deposits received"], ["Dealers", 40, 30], ["Others", 10, 20])
    assert read.payables == [1863, 1599]


@pytest.mark.parametrize("small, others", [PAIRS[0], PAIRS[4]], ids=["by law", "others"])
def test_what_is_owed_for_machines_is_not_added_to_the_bills(tmp_path: Path, small: str, others: str) -> None:
    read = _read(tmp_path, ["Trade payables"], [small, 185, 100], [others, 1414, 1763], ["Other financial liabilities"], ["Creditors for capital goods", 50, 40])
    assert read.payables == [1863, 1599]


def test_an_amount_without_a_name_is_not_taken_for_the_others(tmp_path: Path) -> None:
    read = _read(tmp_path, ["Trade payables"], ["MSME", 185, 100], ["", 185, 100], ["Statutory dues", 20, 10])
    assert read.payables == [100, 185]


def test_the_notes_below_the_balance_sheet_do_not_count_again(tmp_path: Path) -> None:
    small, others = PAIRS[0]
    notes = [["Note 12: ageing of the trade payables"], ["MSME", 150, 80], ["Others", 1400, 1700]]
    read = read_file(workbook(tmp_path, [*INCOME, *ASSETS, ["Trade payables"], [small, 185, 100], [others, 1414, 1763], *END, *notes]))
    assert read.payables == [1863, 1599]


@pytest.mark.parametrize("name", [
    "Interest due to micro and small enterprises", "Loans to micro and small enterprises", "Sales to MSME customers", "Trade receivables from MSMEs",
    "Payments to micro and small enterprises", "Increase in dues of micro and small enterprises", "Micro irrigation systems", "Statutory dues",
    "Dues to employees", "Advances to MSME suppliers"])
def test_not_every_line_about_small_enterprises_gives_bills(name: str) -> None:
    assert "payables" not in fields_named(name)


# ---- Leases ----

@pytest.mark.parametrize("name", ["Lease liabilities", "(ia) Lease Liabilities", "Lease liability (net)", "Lease obligations", "Finance lease obligations",
                                  "Obligations under finance leases", "Liabilities for leases"])
@pytest.mark.parametrize("loans", [[], [["Borrowings", 900, 800]], [["Total borrowings", 900, 800]]], ids=["no loans", "loans", "total of the loans"])
def test_leases_are_debt_beside_loans_and_without_them(tmp_path: Path, name: str, loans: list[list]) -> None:
    read = _read(tmp_path, *loans, [name, 207, 387], ["Deferred tax liabilities (net)", 80, 90], [name, 179, 154], ["Trade payables", 1599, 1863])
    borrowed = [800, 900] if loans else [0, 0]
    assert read.debt == [borrowed[0] + 541, borrowed[1] + 386]
    assert (read.payables, read.operating_costs) == ([1863, 1599], [1600, 1800])


@pytest.mark.parametrize("owed", [
    [["Borrowings", 900, 800], ["Lease liabilities", 386, 541], ["Total debt", 1286, 1341]],
    [["Total debt", 1286, 1341], ["Trade payables", 1599, 1863], ["Lease liabilities", 386, 541]],
    [["Borrowings", 900, 800], ["Lease liabilities", 386, 541], ["Total borrowings", 1286, 1341]],
], ids=["total debt below", "total debt apart", "in the total of the borrowings"])
def test_leases_in_the_total_of_the_debt_count_once(tmp_path: Path, owed: list[list]) -> None:
    assert _read(tmp_path, *owed).debt == [1341, 1286]


@pytest.mark.parametrize("loans, debt", [([], [None, None]), ([["Borrowings", 900, 800]], [800, 900])], ids=["no loans", "loans"])
def test_operating_leases_are_not_debt(tmp_path: Path, loans: list[list], debt: list) -> None:
    """In American accounts their rent is still among the costs."""
    assert _read(tmp_path, *loans, ["Operating lease liabilities, current", 179, 154], ["Operating lease liabilities, non-current", 207, 387]).debt == debt
    assert _read(tmp_path, *loans, ["Operating lease liabilities", 386, 541]).debt == debt


@pytest.mark.parametrize("name", ["Payment of lease liabilities", "Principal payments of lease liabilities", "Lease liabilities paid", "Interest on lease liabilities",
                                  "Repayment of lease liabilities", "Lease rentals", "Right-of-use assets under lease", "Lease deposits", "Operating lease liabilities"])
def test_not_every_line_about_leases_gives_debt(name: str) -> None:
    assert "debt" not in fields_named(name)
