"""The cash of a company: all its cash and bank lines together, but not what is tied up or only passed through."""
from __future__ import annotations

import itertools
from pathlib import Path
from typing import Any, List

import pandas as pd
import pytest

from src.engine.orchestrator import ModelOrchestrator
from src.ingestion.ingester import UniversalIngester
from src.ingestion.normalizer import NormalizedFinancials
from tests.made_files import FORMATS, read_file

INCOME = [["Revenue from operations", 1000, 1100], ["Cost of goods sold", 600, 660], ["EBITDA", 200, 220], ["Depreciation and amortisation expense", 50, 52],
          ["Finance costs", 5, 5], ["Profit before tax", 145, 163], ["Tax expense", 36, 41]]
EQUIPMENT = ["Property, plant and equipment", 200, 220]
TOTALS = [["Total assets", 500, 520], ["Borrowings", 50, 50], ["Total equity and liabilities", 500, 520]]
CASH, BANK = ["Cash and cash equivalents", 50, 60], ["Bank balances other than cash and cash equivalents", 100, 90]
CASH_FLOWS = [["Net cash from operating activities", 90, 95], ["Payments of cash dividends", 10, 10], ["Net increase in cash and cash equivalents", 5, 10],
              ["Cash and cash equivalents at the beginning of the year", 45, 50], ["Cash and cash equivalents, end of year", 50, 60]]


def _table(rows: List[List[Any]]) -> NormalizedFinancials:
    return UniversalIngester().ingest_dataframe(pd.DataFrame(rows, columns=["Particulars", "FY24", "FY25"]))


def _read(*cash: List[Any]) -> NormalizedFinancials:
    return _table([*INCOME, EQUIPMENT, *cash, *TOTALS])


@pytest.mark.parametrize("write", FORMATS)
def test_the_two_lines_of_indian_law_are_added_up(tmp_path: Path, write: Any) -> None:
    rows = [["Particulars (Rs in lakhs)", "FY24", "FY25"], *INCOME, EQUIPMENT, ["(ii) Cash and cash equivalents", 50, 60], ["(iii) Bank balances other than (ii) above", 100, 90], *TOTALS]
    read = read_file(write(tmp_path, rows))
    assert (read.cash, read.other_assets) == ([150, 150], [150, 150])


@pytest.mark.parametrize("name", [
    "Bank balances other than cash and cash equivalents", "Other bank balances", "Bank balances", "Balances with banks", "Balance with scheduled banks",
    "Cash at bank", "Bank accounts", "Bank balance", "Bank balances (fixed deposits)", "Other bank balances (Rs in lakhs)", "Other bank balances (Note 12)",
    "Unrestricted bank balances", "Bank deposits with original maturity of more than three months but less than 12 months", "Fixed deposits with banks",
    "Term deposits with banks", "Bank deposits", "Deposits with banks", "Balances with banks in current accounts", "Savings account", "Checking account",
    "Petty cash", "Cash in hand", "Cash on hand", "Cheques on hand", "Cash at HDFC Bank", "Balance with State Bank of India", "HDFC Bank current account",
    "Current account with State Bank of India", "Savings a/c in Axis Bank",
    "Fixed deposits with HDFC Bank",
])
def test_every_name_of_cash_and_bank_money_counts(name: str) -> None:
    line = [name, 100, 90]
    assert _read(CASH, line).cash == _read(line, CASH).cash == [150, 150]
    assert _read(line).cash == [100, 90]


@pytest.mark.parametrize("name", [
    "Restricted cash", "Earmarked balances with banks", "Balances with banks - unpaid dividend", "Unclaimed dividend account with bank",
    "Margin money deposits with banks", "Bank deposits pledged as security", "Fixed deposits with banks under lien", "Escrow account with bank",
    "Bank deposits with more than 12 months maturity", "Non-current bank balances", "Deposits with banks held as guarantee",
    "Bank deposits with maturity beyond one year", "Bank balances held on behalf of clients", "Restricted cash and cash equivalents",
    "Cash and bank balances (restricted)",
    "Bank deposits (non-current)", "Cash and bank balances held on behalf of clients", "Balances with banks in dividend accounts",
])
def test_money_that_is_tied_up_does_not_count(name: str) -> None:
    line = [name, 100, 90]
    assert _read(CASH, line).cash == _read(line, CASH).cash == [50, 60]


@pytest.mark.parametrize("name", [
    "Bank loan", "Bank charges", "Bank overdraft", "Cash credit from banks", "Bank borrowings", "Security deposits", "Fixed deposits", "Deposits from customers",
    "Cash sales", "Cash discount", "Cash flow hedge reserve", "Cash surrender value of life insurance", "Bank interest received", "Bank guarantee commission",
    "Loans from banks", "Interest accrued on bank deposits", "Cash dividends paid", "Cash and stock dividends", "Cash and cash equivalents acquired",
    "Cash and cash equivalents held for sale", "Cash burn", "Term loan from HDFC Bank", "Short-term investments", "Balances with government authorities",
    "Cash received from customers", "Cash paid to suppliers",
])
def test_other_lines_with_cash_or_bank_in_their_name_do_not_count(name: str) -> None:
    line = [name, 100, 90]
    assert _read(CASH, line).cash == [50, 60]
    assert _table([INCOME[0], line, *INCOME[1:], EQUIPMENT, CASH, *TOTALS]).cash == [50, 60]


@pytest.mark.parametrize("name", [
    "Cash & cash equivalants", "Cash and cash equivalents (Rs in lakhs)", "Cash and cash equivalents (Refer Note 11)",
    "Cash and balances with Reserve Bank of India", "Cash and marketable securities", "Cash and short-term investments",
    "Cash, cash equivalents and short-term investments", "Cash and equivalents", "Cash equivalents", "Cash", "Cash, cash equivalents and restricted cash",
    "Cash and restricted cash", "Total cash and cash equivalents",
])
def test_the_main_line_of_cash_is_never_lost_beside_another(name: str) -> None:
    line = [name, 50, 60]
    assert _read(line, BANK).cash == _read(BANK, line).cash == [150, 150]
    assert _read(["Restricted cash", 5, 5], line).cash == [50, 60]


def test_a_total_and_its_parts_count_once() -> None:
    total = ["Cash and bank balances", 150, 150]
    for lines in itertools.permutations([CASH, BANK]):
        assert _read(*lines, total).cash == _read(total, *lines).cash == [150, 150]
    parts = [["Balances with banks", 45, 52], ["Cash on hand", 5, 8]]
    assert _read(*parts, CASH, BANK).cash == _read(CASH, *parts, BANK).cash == [150, 150]


def test_what_is_tied_up_is_taken_out_of_a_total() -> None:
    tied = ["Earmarked balances with banks", 10, 12]
    assert _read(["Cash and bank balances", 160, 162], CASH, BANK, tied).cash == [150, 150]
    assert _read(CASH, BANK, tied, ["Total cash and bank balances", 160, 162]).cash == [150, 150]
    assert _read(["Cash and bank balances", 150, 150], tied).cash == [150, 150]


def test_what_is_tied_up_is_not_taken_out_of_cash_that_leaves_it_out() -> None:
    restricted, deposit = ["Restricted cash", 5, 5], ["Bank deposits (non-current)", 7, 8]
    assert _table([*INCOME, restricted, EQUIPMENT, CASH, BANK, restricted, *TOTALS]).cash == [150, 150]
    assert _table([*INCOME, EQUIPMENT, deposit, ["Total non-current assets", 207, 228], CASH, BANK, *TOTALS]).cash == [150, 150]


def test_the_report_on_the_lines_knows_all_lines_of_cash() -> None:
    report = _read(CASH, ["Fixed deposits with HDFC Bank", 100, 90]).coa_mapping_report
    assert report.get("unmapped_labels") == []


def test_a_blank_is_nil_beside_an_amount() -> None:
    assert _read(CASH, ["Other bank balances", None, 90]).cash == [50, 150]
    assert _read(["Cash and cash equivalents", None, 60], ["Other bank balances", None, 90]).cash == [None, 150]


@pytest.mark.parametrize("flows_first", [True, False])
def test_the_cash_flow_statement_is_not_the_cash_held(flows_first: bool) -> None:
    sheet = [EQUIPMENT, CASH, BANK, *TOTALS]
    read = _table([*INCOME, *(CASH_FLOWS if flows_first else []), *sheet, *([] if flows_first else CASH_FLOWS)])
    assert (read.cash, read.opening_cash) == ([150, 150], [45, 50])
    assert _table([*INCOME, EQUIPMENT, CASH, *CASH_FLOWS]).cash == [50, 60]


@pytest.mark.parametrize("beginning, end", [
    ("Cash, cash equivalents and restricted cash, beginning of year", "Cash, cash equivalents and restricted cash, end of year"),
    ("Cash and cash equivalents, January 1", "Cash and cash equivalents, December 31"),
    ("Opening cash and bank balances", "Closing cash and bank balances"), ("Cash and cash equivalents as at 1 April", "Cash and cash equivalents as at 31 March"),
    ("Cash and bank balances at the start of the period", "Cash and bank balances at year end"),
])
def test_cash_at_a_point_of_the_cash_flow_statement_is_not_added(beginning: str, end: str) -> None:
    flows = [["Net cash from operating activities", 90, 95], [beginning, 47, 55], [end, 55, 65]]
    assert _table([*INCOME, *flows, EQUIPMENT, CASH, BANK, *TOTALS]).cash == [150, 150]


def test_what_the_cash_consists_of_is_not_added_to_it() -> None:
    flows = [["Net cash from operating activities", 90, 95], ["Cash on hand", 5, 8], ["Balances with banks in current accounts", 45, 52]]
    assert _table([*INCOME, *flows, EQUIPMENT, CASH, BANK, *TOTALS]).cash == [150, 150]
    accounts = [["Cash on hand", 5, 8], ["First bank", 45, 52], ["Second bank", 100, 90]]  # the names of banks say nothing about the kind of account
    assert _read(["Cash and bank balances", 150, 150], *accounts).cash == [150, 150]


def test_the_notes_below_the_balance_sheet_are_not_added() -> None:
    notes = [["Balances with banks in current accounts", 45, 52], ["Cash on hand", 5, 8], ["Fixed deposits with banks", 100, 90]]
    assert _table([*INCOME, EQUIPMENT, CASH, BANK, *TOTALS, *notes]).cash == [150, 150]


def test_the_only_cash_line_counts_whatever_it_is_called() -> None:
    assert _read(["Cash and cash equivalents including restricted cash", 50, 60]).cash == [50, 60]
    assert _read(["Cash, cash equivalents and restricted cash", 50, 60]).cash == [50, 60]
    assert _read(["Cash, cash equivalents and restricted cash", 50, 60], BANK).cash == [150, 150]
    assert _read(["Cash at end of year", 50, 60]).cash == [50, 60]


def test_a_summary_does_not_add_the_same_cash_again() -> None:
    assert _table([*INCOME, EQUIPMENT, CASH, ["Cash balance", 50, 60]]).cash == [50, 60]
    accounts = [("Sales", 0, 1100), ("Petty cash", 5, 0), ("Cash in hand", 5, 0), ("Retained earnings", 0, 100)]
    assert UniversalIngester().ingest_dataframe(pd.DataFrame(accounts, columns=["Account Name", "Debit", "Credit"])).cash == [10]


def test_a_trial_balance_adds_up_its_accounts() -> None:
    accounts = [("Sales", 0, 1100), ("Cost of goods sold", 660, 0), ("Petty cash", 5, 0), ("Checking account", 55, 0), ("Savings account", 90, 0), ("Bank loan", 0, 40),
                ("Accounts payable", 0, 40), ("Retained earnings", 0, 100)]
    read = UniversalIngester().ingest_dataframe(pd.DataFrame(accounts, columns=["Account Name", "Debit", "Credit"]))
    assert (read.cash, read.debt) == ([150], [40])


def test_the_value_rises_by_the_bank_balance() -> None:
    alone, both, one_line = (ModelOrchestrator().run(_read(*lines).model_dump())["Base"]["dcf_results"] for lines in ([CASH], [CASH, BANK], [["Cash and bank balances", 150, 150]]))
    assert both["equity_value"] == pytest.approx(alone["equity_value"] + 90)
    assert both["price_per_share"] == one_line["price_per_share"]
