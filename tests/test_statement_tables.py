"""Which tables of a file hold the accounts, on several sheets or one below the other, and which line is read from which."""
from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pytest

from src.ingestion.accounts import read_accounts
from src.ingestion.normalizer import NormalizedFinancials
from tests.made_files import FORMATS, read_file, workbook

ASSETS = Path(__file__).parent.parent / "assets"
YEARS = ["31 March 2025", "31 March 2024"]
INCOME = [["Revenue from operations", 14800, 13100], ["Other income", 120, 100], ["Cost of materials consumed", 8600, 7700],
          ["Employee benefits expense", 1900, 1700], ["Other expenses", 2720, 2480], ["Depreciation and amortisation expense", 420, 390],
          ["Finance costs", 160, 180], ["Profit before tax", 1120, 750], ["Tax expense", 280, 190], ["Profit for the year", 840, 560]]
ASSET_LINES = [["Property, plant and equipment", 4200, 3900], ["Inventories", 1350, 1200], ["Trade receivables", 2100, 1850],
               ["Cash and cash equivalents", 640, 520], ["Other current assets", 460, 370], ["Total assets", 8750, 7840]]
OWED_LINES = [["Equity share capital", 1000, 1000], ["Other equity", 3370, 2720], ["Borrowings", 1500, 1700], ["Trade payables", 1980, 1640],
              ["Other current liabilities", 900, 780], ["Total equity and liabilities", 8750, 7840]]
FLOWS = [["Profit before tax", 1120, 750], ["Depreciation and amortisation expense", 420, 390], ["(Increase)/decrease in trade receivables", -250, -180],
         ["Income taxes paid", -300, -200], ["Net cash from operating activities", 1390, 960], ["Purchase of property, plant and equipment", -780, -510],
         ["Net cash used in investing activities", -780, -510], ["Repayment of borrowings", -200, -150], ["Dividends paid", -90, -60],
         ["Net cash used in financing activities", -490, -330], ["Cash and cash equivalents at the beginning of the year", 520, 400],
         ["Cash and cash equivalents at the end of the year", 640, 520]]
DETAILS = [["Note 3: Property, plant and equipment"], ["Land and building", 2000, 1900], ["Plant and machinery", 2200, 2000], ["Total", 4200, 3900],
           ["Note 7: Cash and cash equivalents"], ["Balances with banks", 600, 490], ["Cash on hand", 40, 30], ["Note 11: Borrowings"],
           ["Secured term loan from bank", 1300, 1450], ["Unsecured loans from directors", 200, 250], ["Note 14: Revenue from operations"],
           ["Sale of products", 14300, 12700], ["Sale of services", 500, 400], ["Note 19: Other expenses"], ["Power and fuel", 900, 850],
           ["Freight outward", 1100, 980], ["Rent", 720, 650], ["Note 25: Earnings per share"], ["Profit for the year", 840, 560]]
POLICIES = [["1. Accounting policies"], ["Revenue from sales is recognised on delivery"], ["Cash and cash equivalents comprise cash and bank balances"],
            ["Income tax: current and deferred tax"], ["Financial assets, liabilities, equity, borrowings and EBITDA"], ["Trial balance and other matters"]]
FIGURES = {
    "revenue": [13100, 14800], "other_income": [100, 120], "cogs": [7700, 8600], "operating_costs": [4180, 4620], "depreciation": [390, 420],
    "interest": [180, 160], "pbt": [750, 1120], "tax": [190, 280], "pat": [560, 840], "net_fixed_assets": [3900, 4200], "inventory": [1200, 1350],
    "receivables": [1850, 2100], "cash": [520, 640], "total_assets": [7840, 8750], "share_capital": [1000, 1000], "retained_earnings": [2720, 3370],
    "debt": [1700, 1500], "payables": [1640, 1980], "total_liab_equity": [7840, 8750],
}


def _statement(title: str, heading: str, rows: list[list], years: list[str] | None = None) -> list[list]:
    headings = ["Particulars", *(f"{heading} {year}" for year in years or YEARS)]
    return [["Sunrise Agro Foods Private Limited"], [title], ["(All amounts in Rs. lakhs)"], [], headings, *rows]


PL = _statement("Statement of profit and loss", "For the year ended", INCOME)
BS = _statement("Balance sheet", "As at", [["ASSETS"], *ASSET_LINES, ["EQUITY AND LIABILITIES"], *OWED_LINES])
CF = _statement("Cash flow statement", "For the year ended", FLOWS)
NOTES = _statement("Notes to the financial statements", "As at", DETAILS)
COVER = [["Sunrise Agro Foods Private Limited"], ["Balance sheet, profit and loss, cash flow statement and notes"], ["Income, assets, equity and liabilities"]]


def _figures(read: NormalizedFinancials) -> dict[str, list]:
    return {field: getattr(read, field) for field in FIGURES}


def _all_but_the_costs(read: NormalizedFinancials | None) -> dict[str, list]:
    """The costs matter only in a file that gives no profit."""
    return {field: amounts for field, amounts in (_figures(read) if read else FIGURES).items() if field != "operating_costs"}


def _larger(statement: list[list], *more: list) -> list[list]:
    """The same accounts for the whole group, with other amounts and some lines more."""
    return [*([cell if isinstance(cell, str) else 2 * cell for cell in row] for row in statement), *more]


def _without(statement: list[list], word: str) -> list[list]:
    return [row for row in statement if word not in str(row[:1])]


def _in_crores(rows: list[list]) -> list[list]:
    return [[name, *(round(amount / 100, 1) for amount in amounts)] for name, *amounts in rows]


def _a_year_earlier(statement: list[list]) -> list[list]:
    """The accounts of the year before, with other amounts."""
    years = {"2025": "2024", "2024": "2023"}
    return [[_replaced(cell, years) if isinstance(cell, str) else cell - 50 for cell in row] for row in statement]


def _replaced(text: str, years: dict[str, str]) -> str:
    return next((text.replace(year, before) for year, before in years.items() if year in text), text)


BESIDE = {
    "a cover": ("Cover", COVER),
    "a contents page": ("Index", [["Index"], ["S.No", "Statement", "Page No."], [1, "Balance sheet", 1], [2, "Statement of profit and loss", 2],
                                  [3, "Notes: revenue, total assets, equity, cash", 4]]),
    "a contents page without headings": ("Contents", [["Contents"], ["Balance sheet", 3], ["Revenue from operations", 17], ["Total assets", 5]]),
    "a cash flow statement": ("CF", CF),
    "notes": ("Notes", NOTES),
    "notes that start with the policies": ("Notes", [*NOTES[:4], *POLICIES, *NOTES[4:]]),
    "highlights in another unit": ("Financial highlights", [["Rs in crores"], ["Particulars", "FY25", "FY24"], *_in_crores([
        INCOME[0], ["EBITDA", 1580, 1220], INCOME[-1], ASSET_LINES[-1], ["Net worth", 4370, 3720], ["Total debt", 1500, 1700]])]),
    "ratios": ("Ratios", [["Ratio", "FY25", "FY24"], ["Net profit ratio", 5.7, 4.3], ["Current ratio", 1.7, 1.6], ["Revenue from operations", 14800, 13100],
                          ["Profit after tax", 840, 560]]),
    "quarters": ("Quarterly results", [["Particulars", "Q1 FY25", "Q2 FY25", "Q3 FY25", "Q4 FY25"], ["Revenue from operations", 3500, 3600, 3800, 3900],
                                       ["Profit before tax", 250, 260, 300, 310]]),
    "the first quarter of the next year": ("June results", [["Particulars", "Quarter ended 30 June 2025", "Quarter ended 30 June 2024"],
                                                            ["Revenue from operations", 3900, 3500], ["Profit before tax", 330, 250]]),
    "projections": ("Projections", [["Particulars", "2026", "2027"], ["Revenue from operations", 17000, 19500], ["EBITDA", 1900, 2200], ["Total assets", 9000, 9900],
                                    ["Borrowings", 1200, 900]]),
    "a trial balance": ("TB", [["Ledger", "Debit", "Credit"], ["Sales", None, 14800], ["Purchases", 8600, None], ["Salaries", 1900, None], ["Cash", 640, None],
                               ["Capital account", None, 1000]]),
    "an empty sheet": ("Sheet3", []),
    "headings with nothing below": ("Sheet4", [["Sunrise Agro Foods Private Limited"], ["Particulars", "FY25", "FY24"]]),
    "nothing but headings": ("Sheet5", [["Particulars", "FY25", "FY24"]]),
    "key figures on a sheet without a telling name": ("Sheet9", [["Rs in crores"], ["Particulars", "FY25", "FY24"], *_in_crores([
        INCOME[0], INCOME[-1], ASSET_LINES[3], ASSET_LINES[-1], OWED_LINES[2], OWED_LINES[0]])]),
    "a balance sheet of a later date": ("BS September", _statement("Provisional balance sheet", "As at", _in_crores([*ASSET_LINES, *OWED_LINES]),
                                                                  ["30 September 2025", "30 September 2024"])),
    "a list of companies": ("Data", [["Entity", "Line item", "FY24", "FY25"], ["Acme India", "Revenue from operations", 1, 2], ["Acme India", "Total assets", 3, 4],
                                     ["Acme US", "Revenue from operations", 5, 6], ["Acme US", "Total assets", 7, 8]]),
}


@pytest.mark.parametrize("order", [["PL", "BS"], ["BS", "PL"], ["Sheet2", "Sheet1"]], ids=" ".join)
def test_the_balance_sheet_and_the_income_statement_are_joined_by_their_years(tmp_path, order):
    sheets = {"PL": PL, "BS": BS, "Sheet1": PL, "Sheet2": BS}
    read = read_file(workbook(tmp_path, *((name, sheets[name]) for name in order)))
    assert (_figures(read), read.periods, read.unit) == (FIGURES, ["For the year ended 31 March 2024", "For the year ended 31 March 2025"], "Lakhs")


@pytest.mark.parametrize("first", [True, False], ids=["first", "last"])
@pytest.mark.parametrize("beside", BESIDE)
def test_what_else_a_workbook_holds_changes_nothing(tmp_path, beside, first):
    sheets = [("BS", BS), ("PL", PL)]
    read = read_file(workbook(tmp_path, *([BESIDE[beside], *sheets] if first else [*sheets, BESIDE[beside]])))
    assert (_figures(read), read.periods, read.unit) == (FIGURES, ["For the year ended 31 March 2024", "For the year ended 31 March 2025"], "Lakhs")


PAGES = [["Balance sheet", 3], ["Statement of profit and loss", 4], ["Property, plant and equipment", 9], ["Inventories", 10], ["Trade receivables", 10],
         ["Cash and cash equivalents", 11], ["Equity share capital", 12], ["Borrowings", 13], ["Trade payables", 14], ["Total assets", 15],
         ["Revenue from operations", 16], ["Other income", 16], ["Cost of materials consumed", 17], ["Employee benefits expense", 18], ["Finance costs", 19],
         ["Depreciation and amortisation expense", 19], ["Tax expense", 20], ["Profit for the year", 21], ["EBITDA", 22], ["Total equity and liabilities", 23]]


@pytest.mark.parametrize("contents", [("Index", PAGES), ("Sheet1", PAGES), ("Sheet1", [["Table of contents"], *PAGES]), ("TOC", PAGES)],
                         ids=["Index", "Sheet1", "titled", "TOC"])
@pytest.mark.parametrize("heading", ["FY25", "Amount"])
@pytest.mark.parametrize("balances", [[*ASSET_LINES, *OWED_LINES], ASSET_LINES], ids=["both sides", "assets only"])
def test_page_numbers_are_never_taken_as_the_figures(tmp_path, contents, heading, balances):
    income, balance = ([["Particulars", heading], *(row[:2] for row in rows)] for rows in (INCOME, balances))
    read = read_file(workbook(tmp_path, contents, ("P&L", income), ("BS", balance)))
    given = {field for field in FIGURES if balances != ASSET_LINES or field not in ("share_capital", "retained_earnings", "debt", "payables", "total_liab_equity")}
    assert _figures(read) == {field: [last] if field in given else [None] for field, (_, last) in FIGURES.items()}


def test_a_short_contents_page_is_not_a_balance_sheet(tmp_path):
    contents = [["Balance sheet", 3], ["Total assets", 5], ["Borrowings", 6], ["Trade payables", 2]]
    read = read_file(workbook(tmp_path, ("Index", contents), ("P&L", PL)))
    assert (read.revenue, read.total_assets, read.debt) == ([13100, 14800], [None, None], [None, None])


def test_a_full_set_of_accounts_is_read(tmp_path):
    sheets = [BESIDE["a cover"], BESIDE["a contents page"], ("BS", BS), ("PL", PL), ("CF", CF), BESIDE["notes that start with the policies"], BESIDE["ratios"]]
    read = read_file(workbook(tmp_path, *sheets))
    assert (_figures(read), read.cfo, read.cfi, read.cff) == (FIGURES, [960, 1390], [-510, -780], [-330, -490])
    assert (read.capex, read.dividends, read.history_notes) == ([-510, -780], [-60, -90], [])


@pytest.mark.parametrize("newest_first", [True, False])
def test_the_accounts_of_the_latest_year_are_read(tmp_path, newest_first):
    this_year, last_year = [("BS 2025", BS), ("PL 2025", PL)], [("BS 2024", _a_year_earlier(BS)), ("PL 2024", _a_year_earlier(PL))]
    read = read_file(workbook(tmp_path, *([*this_year, *last_year] if newest_first else [*last_year, *this_year])))
    assert _figures(read) == FIGURES
    assert any('"PL 2025" and "BS 2025"' in note for note in read.history_notes)


@pytest.mark.parametrize("charge", ["Depreciation", "Finance costs"])
def test_a_charge_that_only_the_cash_flow_statement_gives_is_used(tmp_path, charge):
    flows = [*CF[:6], ["Finance costs", 160, 180], *CF[6:]]
    assert _figures(read_file(workbook(tmp_path, ("PL", _without(PL, charge)), ("BS", BS), ("CF", flows)))) == FIGURES


SETS = {
    "Standalone PL": PL, "Standalone BS": BS, "Consolidated PL": _larger(PL, ["Share of profit of associates", 5, 6]),
    "Consolidated BS": _larger(BS, ["Provisions", 7, 8], ["Deferred tax liabilities", 9, 9]),
    "Acme": [*PL, *BS[5:]], "Beta": _larger([*PL, *BS[5:]], ["Provisions", 7, 8]),
}


@pytest.mark.parametrize("order", [
    ["Standalone PL", "Standalone BS", "Consolidated PL", "Consolidated BS"], ["Consolidated BS", "Standalone BS", "Standalone PL", "Consolidated PL"],
    ["Standalone BS", "Consolidated BS", "Standalone PL", "Consolidated PL"], ["Acme", "Beta"],
], ids=" ".join)
def test_the_statements_of_two_sets_of_accounts_are_not_mixed(tmp_path, order):
    """The first one counts, and the reader is told which one that is."""
    read = read_file(workbook(tmp_path, *((name, SETS[name]) for name in order)))
    used = '"Acme"' if "Acme" in order else '"Standalone PL" and "Standalone BS"'
    assert _figures(read) == FIGURES
    assert any(f"{used}." in note for note in read.history_notes)


@pytest.mark.parametrize("names", [["P&L summary", "BS summary"], ["Projected P&L", "Projected BS"]], ids=" ".join)
def test_statements_whose_names_sound_like_extracts_are_joined_when_there_are_no_others(tmp_path, names):
    assert _figures(read_file(workbook(tmp_path, *zip(names, [PL, BS])))) == FIGURES


def test_statements_in_different_units_are_not_added_up(tmp_path):
    balance = [["(Rs in crores)"] if "lakhs" in str(row) else row for row in BS]
    with pytest.raises(ValueError, match='"P&L" in Lakhs.*"BS" in Crores'):
        read_file(workbook(tmp_path, ("P&L", PL), ("BS", balance)))


def test_the_balance_sheet_counts_and_not_the_notes_below_the_income_statement(tmp_path):
    """The notes repeat the other expenses one by one."""
    read = read_file(workbook(tmp_path, ("PL", [*PL, *DETAILS]), ("Financial position", BS)))
    assert _all_but_the_costs(read) == _all_but_the_costs(None)


def test_a_trading_account_and_a_profit_and_loss_account_belong_together(tmp_path):
    trading = [["Particulars", "FY25", "FY24"], ["Sales", 14800, 13100], ["Cost of goods sold", 8600, 7700], ["Gross profit", 6200, 5400]]
    results = [["Particulars", "FY25", "FY24"], ["Gross profit", 6200, 5400], *INCOME[1:2], *INCOME[3:]]
    read = read_file(workbook(tmp_path, ("Trading account", trading), ("P&L account", results), ("Balance sheet", BS)))
    assert _figures(read) == FIGURES


def test_the_notes_are_known_by_their_title_too(tmp_path):
    headings = ["Particulars", "FY25", "FY24"]
    notes = [["Notes to the financial statements"], headings, ["Power and fuel", 900, 850], ["Freight outward", 1100, 980], ["Rent", 720, 650]]
    sheets = [("Income", [headings, *INCOME[:2]]), ("Expenses", [headings, *INCOME[2:7]]), ("Results", [headings, *INCOME[7:]]), ("Sheet4", notes),
              ("BS", [headings, *ASSET_LINES, *OWED_LINES])]
    assert _figures(read_file(workbook(tmp_path, *sheets))) == FIGURES


@pytest.mark.parametrize("loans_first", [True, False])
def test_a_balance_that_two_sheets_give_is_counted_once(tmp_path, loans_first):
    """The sheet that lists the liabilities counts, and not the one with details of some loans."""
    headings = ["Particulars", "FY25", "FY24"]
    loans = [headings, ["Term loan from HDFC Bank", 900, 1000], ["Vehicle loan from ICICI Bank", 350, 400]]
    sheets = {"P&L": INCOME, "Assets": ASSET_LINES, "Liabilities": OWED_LINES}
    tables = [(name, [headings, *rows]) for name, rows in sheets.items()]
    read = read_file(workbook(tmp_path, *([("Bank loans", loans), *tables] if loans_first else [*tables, ("Bank loans", loans)])))
    assert _figures(read) == FIGURES


def test_accounts_spread_over_more_sheets_are_put_together(tmp_path):
    headings = ["Particulars", "FY25", "FY24"]
    parts = {"Income": INCOME[:2], "Expenses": INCOME[2:7], "Profit": INCOME[7:], "Assets": ASSET_LINES, "Liabilities": OWED_LINES}
    read = read_file(workbook(tmp_path, ("Cover", COVER), *((name, [headings, *rows]) for name, rows in parts.items())))
    assert (_figures(read), read.periods) == (FIGURES, ["FY24", "FY25"])


def test_costs_on_several_sheets_are_all_counted(tmp_path):
    parts = {"Income": INCOME[:2], "Material": INCOME[2:3], "Staff": INCOME[3:4], "Overheads": INCOME[4:5], "Results": INCOME[5:],
             "Balance sheet": [*ASSET_LINES, *OWED_LINES]}
    read = read_file(workbook(tmp_path, *((name, [["Particulars", "FY25", "FY24"], *rows]) for name, rows in parts.items())))
    assert _figures(read) == FIGURES


def test_an_unknown_cost_on_a_sheet_of_its_own_leaves_the_costs_open(tmp_path):
    headings = ["Particulars", "FY25", "FY24"]
    costs = [headings, *INCOME[2:7], ["Miscellaneous", 40, 30]]
    read = read_file(workbook(tmp_path, ("Income", [headings, *INCOME[:2]]), ("Expenses", costs), ("Balance sheet", [headings, *ASSET_LINES, *OWED_LINES])))
    assert (read.revenue, read.operating_costs) == ([13100, 14800], [None, None])


@pytest.mark.parametrize(("income", "balance"), [
    (["Particulars", "Amount"], ["Particulars", "Rs."]), (["Particulars", "Amount"], ["Particulars", "31-Mar-25"]),
    (["Particulars", "Year ended 31-Mar-25"], ["Particulars", "Closing balance"]),
])
def test_two_sheets_with_one_column_of_amounts_each_belong_together(tmp_path, income, balance):
    rows = [[income, *(row[:2] for row in INCOME)], [balance, *(row[:2] for row in [*ASSET_LINES, *OWED_LINES])]]
    read = read_file(workbook(tmp_path, ("P&L", rows[0]), ("BS", rows[1])))
    assert (_figures(read), read.periods) == ({field: [last] for field, (_, last) in FIGURES.items()}, income[1:])


def test_years_named_by_words_are_matched_by_what_they_say(tmp_path):
    income = [["Particulars", "Current year", "Previous year"], *INCOME]
    balance = [["Particulars", "Figures for the previous reporting period", "Figures for the current reporting period"],
               *([name, last, this] for name, this, last in [*ASSET_LINES, *OWED_LINES])]
    assert _figures(read_file(workbook(tmp_path, ("P&L", income), ("BS", balance)))) == FIGURES


@pytest.mark.parametrize("years", [["31 March 2023", "31 March 2022"], ["31 March 2024", "31 March 2023"]])
def test_a_balance_sheet_of_other_years_is_not_left_out_silently(tmp_path, years):
    balance = _statement("Balance sheet", "As at", [*ASSET_LINES, *OWED_LINES], years)
    with pytest.raises(ValueError, match=f'"BS".*As at {years[0]}.*"P&L".*For the year ended 31 March 2025'):
        read_file(workbook(tmp_path, ("P&L", PL), ("BS", balance)))


@pytest.mark.parametrize("headings", [["Amount", "Amount"], ["31 March 2025", "31 March 2025 (restated)", "31 March 2024"]], ids=len)
def test_a_balance_sheet_whose_years_are_not_certain_is_not_guessed(tmp_path, headings):
    balance = [["Particulars", *headings], *([name, this, *([this + 1] if len(headings) > 2 else []), last] for name, this, last in [*ASSET_LINES, *OWED_LINES])]
    with pytest.raises(ValueError, match='The balance sheet "BS" has the columns'):
        read_file(workbook(tmp_path, ("P&L", PL), ("BS", balance)))


def test_a_trial_balance_is_read_alone(tmp_path):
    """A balance sheet beside it repeats its ledgers, grouped in another way."""
    ledgers = [["Ledger", "Debit", "Credit"], ["Sales", None, 14800], ["Purchases", 8600, None], ["Salaries", 1900, None], ["Cash", 640, None]]
    balance = [["Particulars", "Current year"], *(row[:2] for row in [*ASSET_LINES, *OWED_LINES])]
    read = read_file(workbook(tmp_path, ("Balance sheet", balance), ("TB", ledgers)))
    assert (read.revenue, read.cash, read.total_assets) == ([14800], [640], [None])


def test_a_cash_flow_statement_of_other_years_is_left_out_with_a_note(tmp_path):
    flows = _statement("Cash flow statement", "For the year ended", FLOWS, ["31 March 2023", "31 March 2022"])
    read = read_file(workbook(tmp_path, ("P&L", PL), ("BS", BS), ("Cash flow", flows)))
    assert (_figures(read), read.cfo) == (FIGURES, [None, None])
    assert any("Cash flow" in note for note in read.history_notes)


def test_a_unit_that_only_the_cover_states_is_kept(tmp_path):
    unsaid = [[row for row in sheet if "lakhs" not in str(row)] for sheet in (PL, BS)]
    cover = [*COVER, ["All amounts are in Rs. lakhs unless stated otherwise"]]
    read = read_file(workbook(tmp_path, ("Cover", cover), ("P&L", unsaid[0]), ("BS", unsaid[1])))
    assert (_figures(read), read.unit, read.currency) == (FIGURES, "Lakhs", "INR")


def test_a_unit_that_the_cover_states_for_something_else_is_not_that_of_the_accounts(tmp_path):
    read = read_file(workbook(tmp_path, ("Cover", [*COVER, ["The group had a turnover of Rs. 900 crores (Rs. in crores)"]]), ("P&L", PL), ("BS", BS)))
    assert (_figures(read), read.unit) == (FIGURES, "Lakhs")


def test_a_currency_that_only_the_notes_mention_is_not_that_of_the_accounts(tmp_path):
    unsaid = [[["(Amounts in lakhs)"] if "lakhs" in str(row) else row for row in sheet] for sheet in (PL, BS)]
    notes = [*NOTES, ["Loans of US dollar 5 million were hedged"]]
    read = read_file(workbook(tmp_path, ("P&L", unsaid[0]), ("BS", unsaid[1]), ("Notes", notes)))
    assert (_figures(read), read.currency, read.currency_named) == (FIGURES, "INR", False)


def test_a_workbook_with_several_companies_only_says_so(tmp_path):
    with pytest.raises(ValueError, match="several sets of accounts"):
        read_file(workbook(tmp_path, BESIDE["a cover"], BESIDE["a list of companies"]))


@pytest.mark.parametrize("sheets", [
    [("Cover", COVER)], [("Cover", COVER), ("Policies", POLICIES)], [("Cover", COVER), ("Index", PAGES)], [("Sheet1", PAGES), ("Sheet2", [])],
    [("Sheet1", []), ("Sheet2", [])], [("Sheet1", [])],
], ids=["cover", "cover and policies", "cover and contents", "page numbers", "empty sheets", "empty sheet"])
def test_a_workbook_without_accounts_says_what_is_missing(tmp_path, sheets):
    with pytest.raises(ValueError, match="Could not detect Revenue or Total Assets.*names of the lines.*for each year"):
        read_accounts(workbook(tmp_path, *sheets))


def test_a_sheet_is_read_to_its_end(tmp_path):
    customers = [[f"Ramesh {number}", 1, 1] for number in range(900)]
    read = read_file(workbook(tmp_path, ("P&L", PL), ("BS", [*BS[:5], *customers, *BS[5:]])))
    assert _all_but_the_costs(read) == _all_but_the_costs(None)


def _one_below_the_other(*tables: list[list]) -> list[list]:
    return [row for table in tables for row in [*table, []]]


@pytest.mark.parametrize("write", FORMATS)
@pytest.mark.parametrize("order", [["income", "balance"], ["balance", "income"]], ids=" ".join)
def test_tables_one_below_the_other_are_joined_by_their_years(tmp_path, write, order):
    tables = {"income": PL, "balance": [["Particulars", "Note", "As at 31 March 2024", "As at 31 March 2025"],
                                        *([name, 7, last, this] for name, this, last in [*ASSET_LINES, *OWED_LINES])]}
    assert _figures(read_file(write(tmp_path, _one_below_the_other(*(tables[name] for name in order))))) == FIGURES


@pytest.mark.parametrize("write", FORMATS)
@pytest.mark.parametrize("wider_first", [True, False])
def test_tables_without_years_one_below_the_other_are_joined(tmp_path, write, wider_first):
    """The accounts of a single year, one of them with a column for the number of the schedule."""
    narrow, wide = [["Particulars", "Amount"]], [["Particulars", "Sch", "Rs."]]
    if wider_first:
        tables = [[*wide, *([name, 3, this] for name, this, _ in INCOME)], [*narrow, *(row[:2] for row in [*ASSET_LINES, *OWED_LINES])]]
    else:
        tables = [[*narrow, *(row[:2] for row in INCOME)], [*wide, *([name, 3, this] for name, this, _ in [*ASSET_LINES, *OWED_LINES])]]
    read = read_file(write(tmp_path, _one_below_the_other(*tables)))
    assert _figures(read) == {field: [last] for field, (_, last) in FIGURES.items()}


@pytest.mark.parametrize("write", FORMATS)
def test_a_unit_at_the_top_holds_for_every_table_below(tmp_path, write):
    quarters = [["Sunrise Agro Foods (Rs. in lakhs)"], ["Particulars", "Q1 FY25", "Q2 FY25"], ["Revenue from operations", 3500, 3600], ["EBITDA", 380, 390]]
    unsaid = [[row for row in statement if row and "lakhs" not in str(row)] for statement in (PL, BS)]
    read = read_file(write(tmp_path, _one_below_the_other(quarters, *unsaid)))
    assert (_figures(read), read.unit) == (FIGURES, "Lakhs")


@pytest.mark.parametrize("quarters", [["Q1 FY25", "Q2 FY25", "Q3 FY25", "Q4 FY25"], ["2024-06-30", "2024-09-30", "2024-12-31", "2025-03-31"]],
                         ids=["by name", "by date"])
def test_quarters_in_more_detail_than_the_years_are_not_read_as_years(tmp_path, quarters):
    short = _without(_without(_without(PL, "Cost of"), "Employee"), "Other expenses")
    detailed = [["Particulars", *quarters], *([name, *[this / 4] * 4] for name, this, _ in INCOME)]
    read = read_file(workbook(tmp_path, ("Results", detailed), ("P&L", short), ("BS", BS)))
    assert (read.revenue, read.pat, read.cogs) == ([13100, 14800], [560, 840], [None, None])


@pytest.mark.parametrize("write", FORMATS)
def test_a_table_of_quarters_below_the_years_is_not_read_as_years(tmp_path, write):
    quarters = [["Quarters"], ["Report Date", "2024-06-30", "2024-09-30", "2024-12-31", "2025-03-31"], ["Sales", 3500, 3600, 3800, 3900],
                ["Expenses", 3100, 3200, 3300, 3400], ["Operating Profit", 400, 400, 500, 500]]
    read = read_file(write(tmp_path, _one_below_the_other(PL, quarters, BS)))
    assert (_figures(read), read.ebit) == (FIGURES, [None, None])


@pytest.mark.parametrize("write", FORMATS)
def test_headings_repeated_on_every_page_are_not_amounts(tmp_path, write):
    headings = ["Particulars", 2025, 2024]
    pages = [[headings, *INCOME[:4]], [["Revenue", 2025, 2024], *INCOME[4:]], [headings, *ASSET_LINES], [["Borrowings", 2025, 2024], *OWED_LINES]]
    read = read_file(write(tmp_path, _one_below_the_other(*pages)))
    assert (_figures(read), read.periods) == (FIGURES, ["2024", "2025"])


@pytest.mark.parametrize("write", FORMATS)
def test_a_balance_sheet_that_goes_on_on_the_next_page_is_one(tmp_path, write):
    headings = ["Particulars", 2025, 2024]
    read = read_file(write(tmp_path, _one_below_the_other([headings, *INCOME], [headings, *ASSET_LINES, *OWED_LINES[:2]], [headings, *OWED_LINES[2:]])))
    assert _figures(read) == FIGURES


@pytest.mark.parametrize("write", FORMATS)
@pytest.mark.parametrize("capital", [[2000, 2000], [2001, 2000], [2025, 2024]], ids=str)
@pytest.mark.parametrize("years", [["FY25", "FY24"], [2025, 2024]], ids=str)
def test_amounts_that_look_like_years_do_not_cut_the_balance_sheet_in_two(tmp_path, write, capital, years):
    balance = [["Particulars", *years], *ASSET_LINES, ["Equity share capital", *capital], *OWED_LINES[1:]]
    read = read_file(write(tmp_path, _one_below_the_other([["Particulars", *years], *INCOME], balance)))
    others = {field: amounts for field, amounts in FIGURES.items() if field != "share_capital"}
    assert {field: getattr(read, field) for field in others} == others
    assert read.share_capital == capital[::-1] or capital == years  # then nothing tells them from headings


FORECASTS = [["Particulars", "FY24A", "FY25A", "FY26E", "FY27E"], ["Revenue from operations", 1380, 1560, 1800, 2000], ["EBITDA", 200, 240, 300, 350],
             ["Total assets", 1021, 1218, 1300, 1400], ["Subtotal below the names", None, None, 5, 6]]


@pytest.mark.parametrize("write", FORMATS)
@pytest.mark.parametrize("headings", [
    ["FY24A", "FY25A", "FY26E", "FY27E"], ["FY24", "FY25", "FY26 (E)", "FY27 (E)"], ["2023-24", "2024-25", "2025-26 Projected", "2026-27 Projected"],
    ["2024", "2025", "Forecast 2026", "Forecast 2027"], ["FY24", "FY25", "Budget FY25", "Budget FY26"], ["Mar-24", "Mar-25", "Mar-26F", "Mar-27F"],
], ids=lambda headings: headings[-1])
def test_forecast_years_are_not_taken_as_reported(tmp_path, write, headings):
    read = read_file(write(tmp_path, [["Particulars", *headings], *FORECASTS[1:]]))
    assert (read.periods, read.revenue, read.ebitda, read.total_assets) == (headings[:2], [1380, 1560], [200, 240], [1021, 1218])
    assert any(headings[2] in note and headings[3] in note for note in read.history_notes)


@pytest.mark.parametrize("write", FORMATS)
@pytest.mark.parametrize("above", [True, False])
def test_the_line_above_or_below_the_years_can_mark_the_forecasts(tmp_path, write, above):
    """The layout banks ask for with a loan application."""
    years, status = ["Particulars", "2023-24", "2024-25", "2025-26", "2026-27"], ["", "Audited", "Audited", "Estimated", "Projected"]
    read = read_file(write(tmp_path, [["Operating statement"], *([status, years] if above else [years, status]), *FORECASTS[1:]]))
    assert (read.periods, read.revenue, read.ebitda, read.total_assets) == (["2023-24", "2024-25"], [1380, 1560], [200, 240], [1021, 1218])
    assert any("2025-26" in note and "2026-27" in note for note in read.history_notes)


@pytest.mark.parametrize("write", FORMATS)
def test_a_mark_over_several_years_holds_for_all_of_them(tmp_path, write):
    """In merged cells only the first one has the text."""
    status, years = ["", "Audited", "", "Projected", ""], ["Particulars", "2021-22", "2022-23", "2023-24", "2024-25"]
    read = read_file(write(tmp_path, [status, years, *FORECASTS[1:]]))
    assert (read.periods, read.revenue) == (["2021-22", "2022-23"], [1380, 1560])


@pytest.mark.parametrize("write", FORMATS)
def test_years_that_have_not_ended_are_not_taken_as_reported(tmp_path, write):
    this_year = date.today().year
    headings = ["Particulars", *(str(this_year + ahead) for ahead in range(-1, 3))]
    read = read_file(write(tmp_path, [headings, *FORECASTS[1:]]))
    assert (read.periods, read.revenue) == (headings[1:3], [1380, 1560])


@pytest.mark.parametrize("write", FORMATS)
@pytest.mark.parametrize("years", [["FY26E", "FY27E"], [str(date.today().year + 1), str(date.today().year + 2)]])
def test_a_business_plan_with_forecast_years_only_is_read(tmp_path, write, years):
    read = read_file(write(tmp_path, [["Particulars", *years], ["Revenue from operations", 1800, 2000], ["EBITDA", 300, 350], ["Total assets", 1300, 1400]]))
    assert (read.periods, read.revenue, read.history_notes) == (years, [1800, 2000], [])


@pytest.mark.parametrize("name", ["kaveri-solution.xlsx"])
def test_a_model_of_a_company_gives_its_reported_years(name):
    read = read_file(ASSETS / name)
    assert (read.periods, read.unit) == (["FY23A", "FY24A", "FY25A"], "Crores")
    given = {"revenue": [1000, 1120, 1243.2], "cogs": [585, 649.6, 716.1], "pbt": [126.6, 160.5, 192.6], "pat": [94.7, 120.1, 144.1],
             "cash": [222.8, 239.8, 269.5], "debt": [300, 270, 240], "total_assets": [826.2, 896.9, 985.9]}
    assert {field: getattr(read, field) for field in given} == {field: pytest.approx(amounts) for field, amounts in given.items()}


def _screener_export() -> list[list[Any]]:
    """The layout of the data sheet that screener.in exports."""
    years, quarters = ["2024-03-31 00:00:00", "2025-03-31 00:00:00"], ["2024-12-31 00:00:00", "2025-03-31 00:00:00"]
    return [
        ["COMPANY NAME", "SUNRISE AGRO LTD"], ["LATEST VERSION", 2.1, "PLEASE DO NOT MAKE ANY CHANGES TO THIS SHEET"], [], ["META"], ["Face Value", 5],
        ["Current Price", 1141.5], ["Market Capitalization", 46325.05], [], ["PROFIT & LOSS"], ["Report Date", *years], ["Sales", 13100, 14800],
        ["Raw Material Cost", 7700, 8600], ["Change in Inventory", None, None], ["Employee Cost", 1700, 1900], ["Other Expenses", 2480, 2720],
        ["Other Income", 100, 120], ["Depreciation", 390, 420], ["Interest", 180, 160], ["Profit before tax", 750, 1120], ["Tax", 190, 280],
        ["Net profit", 560, 840], ["Dividend Amount", 60, 90], [], [], ["Quarters"], ["Report Date", *quarters], ["Sales", 3800, 3900], ["Expenses", 3300, 3400],
        ["Operating Profit", 500, 500], [], ["BALANCE SHEET"], ["Report Date", *years], ["Equity Share Capital", 1000, 1000], ["Reserves", 2720, 3370],
        ["Borrowings", 1700, 1500], ["Other Liabilities", 2420, 2880], ["Total", 7840, 8750], ["Net Block", 3900, 4200], ["Capital Work in Progress", 90, 150],
        ["Other Assets", 3850, 4400], ["Total", 7840, 8750], ["Receivables", 1850, 2100], ["Inventory", 1200, 1350], ["Cash & Bank", 520, 640], [],
        ["CASH FLOW:"], ["Report Date", *years], ["Cash from Operating Activity", 960, 1390], ["Cash from Investing Activity", -510, -780], [], ["PRICE:", 511.1, 565.9],
    ]


def test_an_export_from_screener_is_read(tmp_path):
    names_only = [["Narration", "Mar-24", "Mar-25"], ["Sales", None, None], ["Operating Profit", None, None]]
    read = read_file(workbook(tmp_path, ("Profit & Loss", names_only), ("Data Sheet", _screener_export())))
    assert (read.revenue, read.depreciation, read.interest, read.pbt, read.tax, read.pat) == (
        [13100, 14800], [390, 420], [180, 160], [750, 1120], [190, 280], [560, 840])
    assert (read.net_fixed_assets, read.receivables, read.inventory, read.cash, read.debt, read.share_capital) == (
        [3900, 4200], [1850, 2100], [1200, 1350], [520, 640], [1700, 1500], [1000, 1000])
    assert (read.ebit, read.cfo, read.cfi) == ([None, None], [960, 1390], [-510, -780])
