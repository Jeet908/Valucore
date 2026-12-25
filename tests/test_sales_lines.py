"""Which lines of a set of accounts give its sales, its debt and its tax."""
from __future__ import annotations

from difflib import SequenceMatcher
from typing import Any

import pandas as pd
import pytest

from src.ingestion import coa_agent
from src.ingestion.ingester import UniversalIngester
from src.ingestion.normalizer import NormalizedFinancials

COSTS = [["Cost of goods sold", 700, 760], ["Employee benefit expense", 150, 160]]
BALANCES = [["Trade receivables", 300, 360], ["Total assets", 1021, 1218]]
SALES = [1380, 1560]


def _read(*rows: list[Any]) -> NormalizedFinancials:
    return UniversalIngester().ingest_dataframe(pd.DataFrame(rows, columns=["Particulars", "FY24", "FY25"]))


@pytest.mark.parametrize("name", [
    "Sales", "SALES", "Sale", "Total sales", "Net sales", "Gross sales", "Sales (net)", "Sales - net", "Sales, net", "Sales:", "1. Sales",
    "I. Sales", "(a) Sales", "Sales A/c", "Sales Account", "By Sales", "By Sales A/c", "Sales income", "Sales revenue", "Sales turnover",
    "Sales & services", "Sales / Receipts", "Sales during the year", "Sales (Rs in lakhs)", "Sales (excluding GST)", "Sales net of taxes",
    "Sales @ 18%", "GST Sales 18%", "Tax free sales", "Sales of products", "Sale of goods", "Sale of services", "Sale of products and services",
    "Domestic sales", "Export sales", "Sales - Pune branch", "Sale of scrap", "Turnover", "Net turnover", "Revenue", "Revenues", "net_sales",
    "Revenue from operations", "Revenue from contracts with customers", "Service revenue", "Total income from operations (net)",
])
def test_a_line_of_sales_is_read_whatever_it_is_called(name):
    read = _read([name, *SALES], *COSTS, *BALANCES)
    assert (read.revenue, read.operating_costs, read.total_assets) == (SALES, [150, 160], [1021, 1218])


@pytest.mark.parametrize("name", [
    "Receipts", "Gross receipts", "Total receipts", "Professional receipts", "Contract receipts", "Receipts from profession", "Income",
    "Total income", "Service income", "Income from services", "Income from operations", "Consultancy income", "Consulting fees received",
    "Professional fees received", "Fees received", "Service charges received", "Commission income", "Commission received", "Job work income",
])
def test_the_income_of_those_who_do_not_call_it_sales_is_read(name):
    read = _read([name, *SALES], *COSTS, *BALANCES)
    assert (read.revenue, read.operating_costs) == (SALES, [150, 160])


NOT_SALES = [
    "Cost of sales - freight", "Sales tax", "GST on sales", "Sales tax payable", "Sales promotion", "Sales commission", "Sales incentives",
    "Sales staff salaries", "Sales team travel", "Sales office rent", "Selling expenses", "Sales discount", "After-sales service", "Sales target",
    "Sales volume", "Sales (units)", "Sales (tonnes)", "Sales per employee", "Revenue per user", "Sales growth", "Revenue growth %",
    "Growth in turnover (%)", "% of sales", "Days sales outstanding", "Inventory turnover", "Turnover ratio", "Net revenue retention",
    "Deferred revenue", "Unearned revenue", "Unbilled revenue", "Revenue reserve", "Revenue expenditure", "Sales ledger control",
    "Advance against sales", "Profit on sale of fixed assets", "Loss on sale of vehicles", "Proceeds from sale of investments",
    "Sale of fixed assets", "Sale of property, plant and equipment", "Assets held for sale", "Sale of shares in subsidiary",
]


@pytest.mark.parametrize("name", NOT_SALES)
def test_a_line_that_only_mentions_sales_is_not_taken_for_them(name):
    assert _read([name, 12, 13], ["Sales", *SALES], *COSTS, *BALANCES).revenue == SALES
    assert _read([name, 12, 13], *COSTS, *BALANCES).revenue == [None, None]


PRODUCTS, SERVICES = ["Product revenue", 900, 1000], ["Service revenue", 480, 560]
OTHER_INCOME = ["Other income", 20, 25]


@pytest.mark.parametrize("lines", [
    pytest.param([PRODUCTS, SERVICES], id="only its parts"),
    pytest.param([PRODUCTS, SERVICES, ["Total revenue", *SALES]], id="its parts and a total"),
    pytest.param([PRODUCTS, SERVICES, ["Total", *SALES]], id="its parts and a total without a name"),
    pytest.param([PRODUCTS, SERVICES, OTHER_INCOME, ["Total revenue", 1400, 1585]], id="its parts and a total with other income"),
    pytest.param([["Sale of products", 1360, 1540], ["Other operating revenue", 20, 20]], id="products and other operating revenue"),
    pytest.param([["Sale of products", 1360, 1540], ["Other operating revenue", 20, 20], ["Revenue from operations", *SALES], OTHER_INCOME,
                  ["Total income", 1400, 1585]], id="revenue from operations below its parts"),
    pytest.param([["Revenue from operations", *SALES], OTHER_INCOME, ["Total revenue", 1400, 1585]], id="a total with other income"),
    pytest.param([["Sales", *SALES], OTHER_INCOME, ["Total revenue", 1400, 1585]], id="sales, other income and their total"),
    pytest.param([["Sales", *SALES], ["Interest received", 20, 25], ["Total income", 1400, 1585]], id="sales, interest and their total"),
    pytest.param([["Sales", *SALES], ["Domestic sales", 800, 900], ["Export sales", 580, 660]], id="a total above its parts"),
    pytest.param([["Sales", 1000, 1100], ["Service revenue", 380, 460]], id="goods and services"),
    pytest.param([["Sales", 1000, 1100], ["Job work income", 380, 460]], id="goods and job work"),
    pytest.param([["Local sales", 700, 800], ["Export sales", 200, 200], ["Total product sales", 900, 1000], SERVICES], id="a subtotal"),
    pytest.param([["Gross sales", 1500, 1700], ["Less: Sales returns", 120, 140], ["Net sales", *SALES]], id="gross, returns and net"),
    pytest.param([["Sales", 1500, 1700], ["Less: Sales returns", 120, 140]], id="sales and returns"),
    pytest.param([["Sales", 1500, 1700], ["Less: Returns inward", -120, -140]], id="returns with a minus sign"),
    pytest.param([["Domestic sales", 900, 1000], ["Export sales", 600, 700], ["Sales returns", 120, 140]], id="parts and returns"),
    pytest.param([["Gross turnover", 1500, 1700], ["Less: Excise duty", 120, 140], ["Net turnover", *SALES]], id="turnover and excise"),
    pytest.param([["Revenue from operations (gross)", 1500, 1700], ["Less: Excise duty", 120, 140],
                  ["Revenue from operations (net)", *SALES]], id="revenue from operations and excise"),
    pytest.param([["Net sales/income from operations", 1360, 1540], ["Other operating income", 20, 20],
                  ["Total income from operations (net)", *SALES]], id="the total of a stock exchange filing"),
    pytest.param([["Net sales", *SALES], ["Income from operations", 200, 240]], id="operating income of an American company"),
    pytest.param([["Revenue growth %", 12, 13], ["Revenue", *SALES]], id="growth above it"),
    pytest.param([["ARR", 1500, 1700], ["MRR", 125, 142], ["Annual recurring revenue", 1500, 1700], ["GMV", 9000, 9900],
                  ["Revenue", *SALES]], id="the measures of a start-up"),
    pytest.param([["Fees received", 1200, 1300], ["Consultancy income", 180, 260], ["Interest received", 20, 25],
                  ["Total income", 1400, 1585]], id="fees, interest and their total"),
    pytest.param([["Sales", *SALES], ["Net profit", 100, 120], ["Export sales", 580, 660]], id="details below the profit"),
])
def test_sales_given_in_several_lines_are_the_whole_of_them(lines):
    assert _read(*lines, *COSTS, *BALANCES).revenue == SALES


def test_a_total_with_other_income_is_used_where_there_is_nothing_else():
    assert _read(["Consignments", *SALES], OTHER_INCOME, ["Total income", 1400, 1585], *COSTS, *BALANCES).revenue == [1400, 1585]


@pytest.mark.parametrize("name", ["ARR", "Annual recurring revenue", "MRR", "GMV"])
def test_a_start_up_that_reports_no_revenue_is_read_from_its_own_measure(name):
    assert _read([name, *SALES], *COSTS, *BALANCES).revenue == SALES


@pytest.mark.parametrize("name", ["Rent received", "Commission received", "Professional fees received", "Insurance claim received"])
def test_income_is_not_added_to_the_costs(name):
    assert _read(["Sales", *SALES], [name, 12, 13], *COSTS, *BALANCES).operating_costs in ([None, None], [150, 160])


LONG, SHORT = ["Long-term borrowings", 200, 220], ["Short-term borrowings", 100, 140]
DEBT = [300, 360]


@pytest.mark.parametrize("lines", [
    pytest.param([LONG, SHORT], id="long and short term"),
    pytest.param([["Borrowings", 200, 220], ["Trade payables", 80, 90], ["Borrowings", 100, 140]], id="the same name twice"),
    pytest.param([["Long-term debt", 200, 220], ["Notes payable", 100, 140]], id="notes payable"),
    pytest.param([["Secured loans", 200, 220], ["Unsecured loans", 100, 140]], id="secured and unsecured"),
    pytest.param([LONG, SHORT, ["Total borrowings", *DEBT]], id="a total below"),
    pytest.param([["Total debt", *DEBT], LONG, SHORT], id="a total above"),
    pytest.param([["Borrowings", *DEBT], ["Secured loans", 200, 220], ["Unsecured loans", 100, 140]], id="a total without the word"),
    pytest.param([["Term loans", 150, 160], ["Vehicle term loan", 50, 60], ["Total long-term debt", 200, 220], SHORT], id="a subtotal"),
    pytest.param([["Other liabilities (excluding debt)", 24, 19], ["Total debt", *DEBT]], id="a line without debt"),
    pytest.param([LONG, SHORT, ["Net debt", 210, 250], ["Debt equity ratio", 0.5, 0.6], ["Debt to EBITDA", 1.2, 1.1]], id="ratios"),
    pytest.param([LONG, SHORT, ["Repayment of borrowings", -50, -60], ["Proceeds from borrowings", 20, 30],
                  ["Increase in short-term borrowings", 40, 40]], id="movements"),
])
def test_debt_given_in_several_lines_is_the_whole_of_them(lines):
    assert _read(["Sales", *SALES], *COSTS, *lines, *BALANCES).debt == DEBT


@pytest.mark.parametrize("name", [
    "Notes payable", "Loans payable", "Mortgage payable", "Bonds payable", "Debentures", "Line of credit", "Loans from directors",
    "Loan from director", "Loans repayable on demand", "Cash credit", "Cash credit from banks", "Bank overdraft",
])
def test_a_loan_is_debt_whatever_it_is_called_and_never_cash(name):
    read = _read(["Sales", *SALES], *COSTS, [name, *DEBT], ["Cash in hand", 90, 110], *BALANCES)
    assert (read.debt, read.cash) == (DEBT, [90, 110])


@pytest.mark.parametrize("name", [
    "Bad debt expense", "Provision for doubtful debts", "Borrowing costs", "Interest on term loan", "Loan processing fees", "Mortgage receivable",
    "Debenture redemption reserve", "Investment in debentures", "Loans to employees", "Loans and advances",
])
def test_a_line_that_only_mentions_a_loan_is_not_debt(name):
    assert _read(["Sales", *SALES], *COSTS, [name, 12, 13], *BALANCES).debt == [None, None]


def test_a_total_of_the_debt_counts_wherever_it_stands():
    read = _read(["Sales", *SALES], LONG, ["Trade payables", 80, 90], ["Current maturities", 100, 140], *BALANCES, ["Total debt", *DEBT])
    assert read.debt == DEBT


@pytest.mark.parametrize("name", ["Debt weight in capital (D/V)", "Weight of debt", "Opening debt", "Opening balance of borrowings", "Net debt",
                                  "New debt raised", "Target debt"])
def test_a_line_about_the_debt_is_not_added_to_it(name):
    assert _read(["Sales", *SALES], LONG, SHORT, [name, 0.2, 0.3], *BALANCES).debt == DEBT


@pytest.mark.parametrize("name", ["Total equity and liabilities", "Total equity & liabilities", "Total shareholders' equity and liabilities",
                                  "Total liabilities and shareholders' equity", "TOTAL"])
def test_both_sides_of_the_balance_sheet_are_not_the_equity(name):
    read = _read(["Sales", *SALES], *COSTS, ["Share capital", 50, 50], ["Reserves", 400, 500], LONG, SHORT, ["Trade payables", 271, 308],
                 [name, 1021, 1218], *BALANCES)
    assert (read.total_equity, read.total_liab_equity) == ([None, None], [1021, 1218])


@pytest.mark.parametrize("total", ["Total equity and liabilities", "Total equity & liabilities", "Total liabilities & equity",
                                   "Total liabilities and shareholders' equity", "Total liabilities & stockholders' equity"])
def test_notes_below_the_balance_sheet_do_not_count_the_borrowings_twice(total):
    notes = [["Term loans from banks", 150, 170], ["Loans from directors", 50, 50], ["Cash credit", 100, 140]]
    assert _read(["Sales", *SALES], LONG, SHORT, [total, 1021, 1218], *BALANCES, *notes).debt == DEBT


@pytest.mark.parametrize("lines", [
    pytest.param([["Current tax", 40, 50], ["Deferred tax", 10, 10]], id="its parts"),
    pytest.param([["Current tax", 40, 50], ["Deferred tax", 10, 10], ["Total tax expense", 50, 60]], id="its parts and a total"),
    pytest.param([["Current income tax", 40, 50], ["Deferred income tax", 10, 10], ["Total income tax expense", 50, 60]], id="American names"),
    pytest.param([["Provision for doubtful debts", 5, 5], ["Current tax", 40, 50], ["Deferred tax", 10, 10]], id="another provision"),
    pytest.param([["Tax rate", 25, 25], ["Tax expense", 50, 60]], id="the rate above it"),
    pytest.param([["(1) Current tax", 40, 50], ["(2) Deferred tax", 10, 10]], id="numbered"),
])
def test_tax_given_in_several_lines_is_the_whole_of_it(lines):
    assert _read(["Sales", *SALES], *COSTS, *lines, *BALANCES).tax == [50, 60]


@pytest.mark.parametrize("name", ["Deferred tax assets", "Deferred tax liabilities (net)", "Current tax liabilities", "Current tax assets (net)",
                                  "Profit before tax expense", "Profit after tax expense", "Advance tax"])
def test_a_line_that_only_mentions_tax_is_not_added_to_it(name):
    tax = [["Current tax", 40, 50], ["Deferred tax", 10, 10]]
    for lines in ([[name, 700, 800], *tax], [*tax, [name, 700, 800]]):
        assert _read(["Sales", *SALES], *COSTS, *lines, *BALANCES).tax == [50, 60]


@pytest.mark.parametrize(("name", "field"), [
    ("Payables", "payables"), ("Total payables", "payables"), ("Trade and other payables", "payables"), ("Payables and accruals", "payables"),
    ("Account payable", "payables"), ("Receivables", "receivables"), ("Net receivables", "receivables"), ("Total receivables", "receivables"),
    ("Trade and other receivables", "receivables"), ("D&A", "depreciation"), ("Finance charges", "interest"),
])
def test_a_plain_name_is_known(name, field):
    assert getattr(_read(["Sales", *SALES], [name, 71, 83], ["Total assets", 1021, 1218]), field) == [71, 83]


@pytest.mark.parametrize("name", ["Tax payables", "Interest payables", "Dividends payable", "Lease payables", "Other payables", "Tax receivables", "Loan receivables",
                                  "Interest receivables", "Other receivables", "Decrease in receivables", "Increase in trade and other payables"])
def test_what_is_owed_for_something_else_is_not_that_of_the_trade(name):
    read = _read(["Sales", *SALES], [name, 12, 13], ["Trade receivables", 300, 360], ["Trade payables", 150, 170], *COSTS)
    assert (read.receivables, read.payables) == ([300, 360], [150, 170])


@pytest.mark.parametrize(("name", "field", "mentioned"), [
    ("Cost of revenue (exclusive of depreciation and amortization)", "cogs", "depreciation"),
    ("Finance costs (net of interest income)", "interest", "other_income"), ("Borrowing costs", "interest", "debt"),
    ("Gross profit / margin", "gross_profit", "ebit"), ("Operating profit before depreciation", "ebitda", "depreciation"),
    ("Depreciation of property, plant and equipment", "depreciation", "net_fixed_assets"),
    ("1. Depreciation on fixed assets", "depreciation", "net_fixed_assets"), ("Amortisation of intangible assets", "depreciation", "other_assets"),
    ("Property, plant and equipment, net of accumulated depreciation", "net_fixed_assets", "depreciation"),
    ("Other current liabilities", "other_liabilities", "other_assets"), ("Other non-current liabilities", "other_liabilities", "other_assets"),
    ("Other current assets", "other_assets", "other_liabilities"), ("Other non-current assets", "other_assets", "other_liabilities"),
    ("Capital Work in Progress", "other_assets", "inventory"), ("Capital work-in-progress", "other_assets", "inventory"),
    ("Reserves", "retained_earnings", "share_capital"), ("Reserves & Surplus", "retained_earnings", "share_capital"),
])
def test_a_line_is_read_for_what_it_is_and_not_for_what_it_mentions(name, field, mentioned):
    read = _read(["Sales", *SALES], [name, 30, 36])
    assert (getattr(read, field), getattr(read, mentioned)) == ([30, 36], [None, None])


@pytest.mark.parametrize(("measure", "field"), [
    ("COGS % of revenue", "cogs"), ("EBITDA margin", "ebitda"), ("EBITDA growth", "ebitda"), ("Gross margin %", "gross_profit"),
    ("Net profit margin", "pat"), ("Interest coverage ratio", "interest"), ("Interest rate", "interest"), ("Receivable days", "receivables"),
    ("Trade receivables turnover ratio", "receivables"), ("Inventory days", "inventory"), ("Depreciation as % of fixed assets", "depreciation"),
    ("Depreciation as % of fixed assets", "net_fixed_assets"), ("Total assets turnover ratio", "total_assets"), ("Capex % of sales", "capex"),
])
def test_a_rate_or_a_ratio_is_not_an_amount(measure, field):
    assert getattr(_read(["Sales", *SALES], [measure, 0.5, 0.6]), field) == [None, None]


@pytest.mark.parametrize(("movement", "field"), [
    ("(Increase)/decrease in trade receivables", "receivables"), ("Increase / (decrease) in trade payables", "payables"),
    ("Decrease in cash and cash equivalents", "cash"), ("Repayment of borrowings", "debt"), ("Proceeds from issue of share capital", "share_capital"),
    ("Purchase of fixed assets", "net_fixed_assets"), ("Sale of fixed assets", "net_fixed_assets"), ("Loss on sale of fixed assets", "net_fixed_assets"),
    ("Operating profit before working capital changes", "ebit"), ("Impairment of property, plant and equipment", "net_fixed_assets"),
    ("Opening balance of cash", "cash"), ("Cash and cash equivalents at the beginning of the year", "cash"), ("Opening stock", "inventory"),
    ("Inventories at the beginning of the year", "inventory"),
])
def test_a_movement_of_the_year_is_not_a_balance(movement, field):
    assert getattr(_read(["Sales", *SALES], [movement, 5, 6]), field) == [None, None]


@pytest.mark.parametrize("name", ["Total", "TOTAL", "Total (Rs.)", "Grand Total:"])
@pytest.mark.parametrize("sides", [("assets", "owed"), ("owed", "assets")], ids=" ".join)
def test_both_sides_of_a_balance_sheet_may_end_with_just_total(name, sides):
    lines = {"assets": [["Fixed assets", 700, 800], ["Trade receivables", 300, 360], ["Cash", 21, 58]], "owed": [["Capital", 600, 700], ["Term loan", 421, 518]]}
    notes = [["Secured term loan", 400, 500], ["Unsecured loans", 21, 18], ["Total", 421, 518]]
    read = _read(["Sales", *SALES], *COSTS, *(row for side in sides for row in [*lines[side], [name, 1021, 1218]]), *notes)
    assert (read.total_assets, read.total_liab_equity, read.debt) == ([1021, 1218], [1021, 1218], [421, 518])


def test_one_side_of_a_balance_sheet_may_end_with_just_total():
    read = _read(["Sales", *SALES], ["Capital", 600, 700], ["Term loan", 421, 518], ["Total", 1021, 1218], *BALANCES)
    assert (read.total_assets, read.total_liab_equity) == ([1021, 1218], [1021, 1218])


def test_the_total_of_a_trial_balance_is_not_that_of_the_assets():
    rows = [["Sales", None, 1560], ["Purchases", 900, None], ["Cash", 660, None], ["Total", 1560, 1560], ["Grand total", 1560, 1560]]
    read = UniversalIngester().ingest_dataframe(pd.DataFrame(rows, columns=["Ledger", "Debit", "Credit"]))
    assert (read.revenue, read.cash, read.total_assets) == ([1560], [660], [None])


def test_the_total_of_a_note_is_not_that_of_the_balance_sheet():
    notes = [["Considered good", 300, 360], ["Total", 300, 360], ["Less than six months", 300, 360], ["Total", 300, 360]]
    read = _read(["Sales", *SALES], ["Fixed assets", 700, 800], ["Trade receivables", 300, 360], *notes)
    assert (read.total_assets, read.total_liab_equity) == ([None, None], [None, None])


def test_a_long_list_of_customers_is_not_compared_letter_by_letter(monkeypatch):
    compared = []

    class Counted(SequenceMatcher):
        def __init__(self, isjunk: Any, name: str, known: str) -> None:
            compared.append(name)
            super().__init__(isjunk, name, known)

    monkeypatch.setattr(coa_agent.difflib, "SequenceMatcher", Counted)
    customers = [[f"Ramesh {n}", n, n] for n in range(1, 40)]
    assert _read(["Sales", *SALES], *customers, ["Supplier balances outstanding", 80, 90]).payables == [80, 90]
    assert set(compared) == {"supplier balances outstanding"}, "a name without a word in common with a known one cannot match it"
