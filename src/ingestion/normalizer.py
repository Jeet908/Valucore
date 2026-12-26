"""
DataNormalizer: maps raw financial DataFrame rows to a canonical
NormalizedFinancials Pydantic model, regardless of accounting standard.
"""

from __future__ import annotations

import re
from functools import lru_cache
from itertools import dropwhile
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Tuple

import pandas as pd
from pydantic import BaseModel, Field

from src.ingestion.cash import cash_held, names_cash_held
from src.ingestion.charges import Reading, as_the_profit_shows, depreciation_given, interest_given
from src.ingestion.coa_agent import CoAMappingAgent
from src.ingestion.intangibles import mentions_intangibles, names_equipment, names_intangibles
from src.ingestion.leased import includes_leased_assets, names_leased_assets, names_rented_assets, starts_with_leased_assets, with_operating_leases_named
from src.ingestion.lines import Line, Series, add_rows, is_measure, plain_name, without_parts
from src.ingestion.original_cost import at_net_figures, without_what_was_taken_off
from src.ingestion.other_income import names_all_other_income, names_other_income, other_income_given
from src.ingestion.sales import lowers_sales, names_sales, sales_of
from src.ingestion.suppliers import is_part_of_the_bills, owed_to_small_firms, owed_to_the_others, with_named_suppliers
from src.ingestion.tally_groups import looks_like_tally, map_tally_groups


# ---------------------------------------------------------------------------
# Pydantic output model
# ---------------------------------------------------------------------------

class NormalizedFinancials(BaseModel):
    """Canonical representation of financial statements after normalization."""

    # --- Detection metadata ---
    standard: str = ""
    currency: str = "INR"
    currency_named: bool = True  # False when the file does not say, so the currency above is assumed
    unit: Optional[str] = None  # a unit of src.ingestion.units; None when the file does not say
    multiplier: Optional[float] = None
    fiscal_year_end: int = 3
    periods: List[str] = Field(default_factory=list)

    # --- Income Statement ---
    revenue: List[Optional[float]] = Field(default_factory=list)
    cogs: List[Optional[float]] = Field(default_factory=list)
    # Costs between gross profit and EBITDA; None where the file has lines that could not be placed
    operating_costs: List[Optional[float]] = Field(default_factory=list)
    other_income: List[Optional[float]] = Field(default_factory=list)
    gross_profit: List[Optional[float]] = Field(default_factory=list)
    ebitda: List[Optional[float]] = Field(default_factory=list)
    depreciation: List[Optional[float]] = Field(default_factory=list)
    ebit: List[Optional[float]] = Field(default_factory=list)
    interest: List[Optional[float]] = Field(default_factory=list)
    pbt: List[Optional[float]] = Field(default_factory=list)
    tax: List[Optional[float]] = Field(default_factory=list)
    pat: List[Optional[float]] = Field(default_factory=list)

    # --- Balance Sheet: Assets ---
    cash: List[Optional[float]] = Field(default_factory=list)
    receivables: List[Optional[float]] = Field(default_factory=list)
    inventory: List[Optional[float]] = Field(default_factory=list)
    net_fixed_assets: List[Optional[float]] = Field(default_factory=list)
    other_assets: List[Optional[float]] = Field(default_factory=list)
    total_assets: List[Optional[float]] = Field(default_factory=list)

    # --- Balance Sheet: Liabilities & Equity ---
    payables: List[Optional[float]] = Field(default_factory=list)
    debt: List[Optional[float]] = Field(default_factory=list)
    other_liabilities: List[Optional[float]] = Field(default_factory=list)
    share_capital: List[Optional[float]] = Field(default_factory=list)
    retained_earnings: List[Optional[float]] = Field(default_factory=list)
    total_equity: List[Optional[float]] = Field(default_factory=list)
    total_liab_equity: List[Optional[float]] = Field(default_factory=list)

    # --- Cash Flow Statement ---
    cfo: List[Optional[float]] = Field(default_factory=list)
    cfi: List[Optional[float]] = Field(default_factory=list)
    cff: List[Optional[float]] = Field(default_factory=list)
    net_change_in_cash: List[Optional[float]] = Field(default_factory=list)
    opening_cash: List[Optional[float]] = Field(default_factory=list)
    closing_cash: List[Optional[float]] = Field(default_factory=list)

    # --- Other items ---
    dividends: List[Optional[float]] = Field(default_factory=list)
    capex: List[Optional[float]] = Field(default_factory=list)

    # --- Classification flag ---
    is_startup: bool = False

    # --- Accounting standard adjustment flags (pass-through metadata) ---
    lease_standard: str = ""       # e.g. "IND_AS_116", "IFRS_16", "ASC_842"
    revenue_standard: str = ""     # e.g. "IND_AS_115", "IFRS_15", "ASC_606"
    lease_adjustment_applied: bool = False
    revenue_adjustment_applied: bool = False
    coa_mapping_report: Optional[Dict[str, Any]] = None
    history_notes: List[str] = Field(default_factory=list)  # what was left out and how missing lines were worked out


# ---------------------------------------------------------------------------
# Row-label matching helpers
# ---------------------------------------------------------------------------

# "Trade and other payables", but not "Other payables", "Tax payables" or "Provision for doubtful receivables".
_OF_THE_TRADE = (r"^(?!other|.*\b(?:tax|interest|dividends?|leases?|loans?|notes?|financ|salar|employee|statutory|gst|vat|provision|allowance"
                 r"|impairment|doubtful|bad|writ|turnover)).*")

_LEASES = [r"\bleases? (?:liabilit(?:y|ies)|obligations?|payables?)\b", r"\b(?:liabilit(?:y|ies)|obligations?) (?:under|for|on) (?:\w+ )?leases?\b"]

# "Loss after tax", "Profit/(Loss) for the period" and "XI (Loss) or profit for the year", but not "Exchange loss for the year".
_RESULT_AFTER_TAX = (r"^(?:[ivx]+ )?(?:net )?(?:(?:profits?|loss(?:es)?|surplus|deficit)\W+(?:or |and )?){1,2}"
                     r"(?:after (?:income )?tax|for the (?:year|period))")

# Maps canonical field names → lists of regex patterns that match row labels. The names of sales and of other income are in sales.py and other_income.py.
_ROW_PATTERNS: Dict[str, List[str]] = {
    # Income Statement
    "cogs":           [r"cost of materials consumed", r"purchase of stock-in-trade",
                       r"changes in inventories", r"cost of (goods|revenue|sales)",
                       r"material cost", r"cost of material", r"\bcogs\b", r"direct cost"],
    "gross_profit":   [r"gross profit", r"gross margin"],
    "ebitda":         [r"\bebitda\b", r"\bpbdit", r"before interest,? tax(es)?,? (and |& )?(depreciation|d&a)",
                       r"operating profit before depreciation"],
    "depreciation":   [r"depreciation (and|&) amortis", r"depreciation (and|&) amortiz",
                       r"depreciation", r"amortis", r"amortiz", r"\bda\b", r"^d ?& ?a$"],
    "ebit":           [r"\bebit\b", r"operating profit", r"profit from operations", r"operating income",
                       r"\bpbit\b", r"before interest (and|&) tax"],
    "interest":       [r"finance costs?", r"interest (expense|cost|charge|paid|to)", r"borrowing cost", r"interest on",
                       r"^interest( (and|&) (bank|financ|borrowing)|\s*[-:\u2013]|$)", r"\b(bank|loans?|leases?|overdraft) interest$",
                       r"^(net |total |other )*financ(e|ial|ing) (costs?|charges?|expenses?)", r"^total interest$"],
    "other_income":   [],
    "pbt":            [r"profit before exceptional items (and|&) tax", r"profit before tax",
                       r"\bpbt\b", r"\bebt\b", r"(profit|loss|income|earnings|surplus)\b.*\bbefore\b.*\btax", r"pre-?tax (income|profit)"],
    "tax":            [r"tax expenses?", r"provision for (income )?tax", r"income tax( expense)?",
                       r"current tax", r"deferred tax", r"\btax\b"],
    "pat":            [r"profit for the (year|period)", r"profit / \(loss\) for the period",
                       r"profit after tax", r"\bpat\b", r"net (profit|income|loss)", r"net earnings", _RESULT_AFTER_TAX],

    # Balance Sheet – Assets
    "cash":           [r"cash and bank balances?", r"cash and cash equiv", r"balances with banks",
                       r"bank balance", r"\bcash\b", r"(checking|savings) account"],
    "receivables":    [r"trade receivables?", r"accounts receiv", r"sundry debtors?", r"debtors", rf"{_OF_THE_TRADE}\breceivables\b"],
    "inventory":      [r"^inventories$", r"inventories", r"\binventor", r"stock-in-trade", r"\bstock\b"],
    "net_fixed_assets": [r"\bproperty,?(?: plant,?)? (?:and|&) equipment\b", r"property plant", r"net (fixed asset|block|property)",
                          r"\bppe\b", r"net ppe", r"\btangible\b.*\bassets?\b", r"fixed assets?"],
    "other_assets":   [r"other.*asset", r"other non-current", r"other current",
                       r"loans and advances", r"other financial asset", r"capital work[- ]in[- ]progress",
                       r"cwip", r"intangible"],
    "total_assets":   [r"total (non-current and current )?assets?"],

    # Balance Sheet – L&E
    "payables":       [r"trade payables?", r"accounts? payable", r"sundry creditors?", r"creditors", rf"{_OF_THE_TRADE}\bpayables\b"],
    "debt":           [r"borrowings?", r"long-term borrowings?", r"short-term borrowings?",
                       r"long term debt", r"\bdebt\b", r"notes? payable", r"secured loan", r"unsecured loan", r"term loan", r"bank loan",
                       r"loans? (from|payable|repayable)", r"mortgages? (loan|payable)", r"bonds? payable", r"debentures?", r"lines? of credit",
                       r"cash credit", r"overdraft", r"finance lease", r"debt obligations?", *_LEASES],
    "other_liabilities": [r"other.*liabilit", r"other non-current", r"other current",
                           r"provisions", r"deferred liabilit", r"deferred tax liabilit"],
    "share_capital":  [r"equity share capital", r"share capital", r"common stock", r"paid.up capital"],
    "retained_earnings": [r"other equity", r"reserves (and|&) surplus", r"^reserves$", r"retained earning",
                           r"profit and loss (account|reserve)", r"accumulated (profit|deficit|other)"],
    "total_equity":   [r"total equity", r"shareholders.? funds", r"shareholders.? equity",
                       r"stockholders.? equity", r"net worth"],
    "total_liab_equity": [r"total (shareholders.? |stockholders.? )?equity (and|&) liabilit(y|ies)",
                          r"total liabilit(y|ies) (and|&) (shareholders.? |stockholders.? )?equity"],

    # Cash Flow
    "cfo":            [r"(cash|net cash).*(operat)", r"operating activities"],
    "cfi":            [r"(cash|net cash).*(invest)", r"investing activities"],
    "cff":            [r"(cash|net cash).*(financ)", r"financing activities"],
    "net_change_in_cash": [r"\bnet\W+(?:(?:changes?|increase|decrease|and|or)\b\W*){1,3}in cash",
                            r"net cash (increase|decrease|generated|used)"],
    "opening_cash":   [r"opening (cash|balance)", r"cash\b.* at (the )?(beginning|start)"],
    "closing_cash":   [r"closing (cash|balance)", r"cash\b.* at (the )?(end|close)"],

    # Other
    "dividends":      [r"dividend"],
    "capex":          [r"capex", r"capital expenditure", r"purchase of (ppe|fixed asset|property)"],
}


_ROW_EXCLUSIONS: Dict[str, List[str]] = {
    "ebit": [r"ebitda", r"deprec", r"other operating income", r"working capital"],
    "depreciation": [r"ebitda", r"before", r"accumulated", r"d&a\)"],
    "interest": [r"before", r"income", r"received", r"receivable", r"payable", r"accrued", r"controlling", r"minority", r"\bbearing\b", r"\bfree\b"],
    "pbt": [r"interest", r"deprec"],
    "pat": [r"before"],
    "tax": [r"before.*tax", r"after.*tax", r"net of tax", r"\bpbt\b", r"pre-?tax", r"\bebt\b", r"ebitda", r"\bebit\b",
            r"tax.*(asset|liabilit|payable|receivable)"],
    "inventory": [r"changes? in inventor", r"increase.*inventor", r"decrease.*inventor", r"purchase",
                  r"(common|preferred|treasury|capital) stock", r"\b(opening|beginning)\b"],
    "cash": [r"cash credit", r"overdraft", r"\b(opening|beginning|start)\b"],
    "net_fixed_assets": [r"\b(repairs?|maintenance|rent(al)?s?|insurance|expenses?|taxes)\b"],
    "other_assets": [r"liabilit"],
    "other_liabilities": [r"\bassets?\b"],
    "debt": [r"loans and advances", r"interest", r"\b(bad|doubtful)\b", r"\bcosts?\b", r"charges?\b", r"expens", r"\bfees?\b",
             r"receivable", r"investment", r"reserve", r"\b(profit|loss|gain)\b", r"\b(opening|beginning|new|target)\b",
             r"\bpayments?\b.*\blease", r"\blease\b.*\b(payments?|paid)\b",
             r"\boperating lease"],  # their rent is still among the costs
    "total_equity": [r"liabilit"],
    "net_change_in_cash": [r"operat", r"invest", r"financ"],
}

# What changed in the year is not the balance at its end: "(Increase)/decrease in trade receivables", "Repayment of borrowings".
_CHANGES = [r"\b(increase|decrease|change)s?\b.*\bin\b", r"\brepa(yments?|id)\b", r"\bproceeds\b", r"\b(of|on) (sale|disposal)\b",
            r"\b(depreciation|amorti[sz]ation|impairment)\b.* (of|on)\b"]
_MOVEMENTS = [*_CHANGES, r"\b(purchases?|sales?|disposals?|additions?|issue) (of|to)\b", r"\bcash (flows?|generated|used|burn)", r"\bnet cash\b"]
ASSETS = frozenset({"cash", "receivables", "inventory", "net_fixed_assets", "other_assets", "total_assets"})
OWED = frozenset({"payables", "debt", "other_liabilities", "share_capital", "retained_earnings", "total_equity", "total_liab_equity"})
_BALANCES = ASSETS | OWED

# The totals of the balance sheet, each with a name it is known by.
_SIDES = {"total_assets": "total assets", "total_liab_equity": "total equity and liabilities"}
_JUST_TOTAL = re.compile(r"(?:grand )?total\W*(?:(?:rs|inr|usd)\W*)?")

# Lines that together make up the cost of goods sold, or the tax, when no single line gives it.
_COGS_TOTAL = [r"cost of (goods|revenue|sales)", r"\bcogs\b"]
_COGS_PARTS = [r"materials? consumed", r"purchases? of (stock|traded|goods)", r"changes? in inventor"]
_TAX_TOTAL = [r"^total\b.*\btax", r"\btax expenses?\b"]
_TAX_PARTS = [r"^current (income )?tax", r"^deferred (income )?tax", r"\btax\b.*\b(earlier|prior) (year|period)"]
# After the tax paid, and before it when only that is given.
_CASH_FROM_OPERATIONS = [r"^(?!.*\bbefore\b).*\bnet\b.*\boperating activities", r"^(?!.*\bbefore\b).*\boperating activities", r"\bnet\b.*\boperat"]
# A line for losses only. "Net income (loss)" is one for both.
_LOSS, _PROFIT = r"\bloss(es)?\b", r"\b(profits?|income|earnings|surplus|gains?)\b"
_DEBT_TOTAL = [r"\btotal (debt|borrowings?|loans?)\b"]

# Costs between gross profit and EBITDA. A balance with a similar name is not a cost.
_OPERATING_COST_PATTERNS = [
    r"employee", r"\bstaff\b", r"salar", r"\bwages\b", r"payroll", r"personnel", r"remuneration",
    r"\brent\b", r"\brates (and|&) taxes\b", r"utilit", r"power (and|&) fuel", r"electricity", r"insurance",
    r"administrat", r"\bsg&a\b", r"selling", r"marketing", r"advertis", r"distribution", r"freight",
    r"travel", r"legal", r"professional (fee|charge)", r"audit(or)? ?'?s? (fee|remun)", r"repairs?", r"communication",
    r"telephone", r"office", r"printing", r"software (expense|subscription|cost)", r"research (and|&) development", r"\br&d\b",
    r"bad debts?", r"commission (paid|expense)", r"other (operating )?(expense|cost)", r"operating (expense|cost)",
    r"indirect expense", r"miscellaneous expense", r"general expense", r"overhead",
]
_NOT_A_COST = [r"payable", r"receivable", r"prepaid", r"deposit", r"accrued", r"outstanding", r"liabilit", r"asset",
               r"provision", r"equipment", r"income", r"received", r"earned", r"profit", r"^total", r"reserve"]
_COST_SUMMARY = [r"^(other )?operating (expense|cost)s?$", r"^overheads?$"]
# Rows that are not income-statement lines, so they do not leave a cost unaccounted for.
_NO_AMOUNT_ROWS = [r"^total", r"per share", r"\beps\b", r"\bshares\b", r"number of", r"headcount", r"margin", r"%", r"\bnotes?\b"]
# Balances the model has no line for. They are not costs either.
_BALANCE_ROWS = [r"\baccount\b", r"\bloans?\b", r"equipment", r"furniture", r"fixtures", r"vehicle", r"machinery", r"building",
                 r"\bland\b", r"goodwill", r"investments?\b", r"\b(gst|vat|tds)\b", r"capital", r"drawings", r"reserve",
                 r"payable", r"receivable", r"prepaid", r"deposit", r"accrued", r"advance", r"asset", r"liabilit"]
_COST_WORDS = [r"expense", r"cost", r"\bhire", r"lease", r"rental", r"maintenance", r"\bfees?\b", r"charge", r"running", r"loss"]


_A_DIGIT = re.compile(r"\d")
# What a cell holds where there is no amount.
NO_AMOUNT = frozenset({"-", "--", "---", "\u2013", "\u2014", "nan", "none", "null", "nil", "n/a", "na"})


def _any(patterns: List[str], label: str) -> bool:
    return bool(patterns) and re.search("|".join(patterns), label) is not None


@lru_cache(maxsize=8192)
def fields_named(label: str) -> FrozenSet[str]:
    """The fields that a line with this name may give."""
    sales = frozenset({"revenue"} if names_sales(label) else ())
    if is_measure(label):
        return sales
    if not sales and names_other_income(label):
        return frozenset({"other_income"})
    label = without_what_was_taken_off(label)
    name = plain_name(label)
    possible = _ROW_PATTERNS.keys() - _BALANCES if _any(_MOVEMENTS, label.lower()) else _ROW_PATTERNS.keys()
    bills = {"payables"} & possible if owed_to_small_firms(label) else set()
    held = {"cash"} & possible if names_cash_held(label) else set()
    found = {field for field in possible if _any(_ROW_PATTERNS[field], name) and not _any(_ROW_EXCLUSIONS.get(field, []), name)}
    if starts_with_leased_assets(label):
        found = found - {"debt"} | ({"other_assets"} & possible if names_rented_assets(label) else set())
    if "net_fixed_assets" in possible and (names_intangibles(label) or names_leased_assets(label)):
        found = found - {"other_assets"} | {"net_fixed_assets"}
    return sales | bills | held | found


def _parse_financial_number(raw: Any) -> Optional[float]:
    """Parses formatted accounting numbers: $1,234.50, (450.00), ₹2,400, 12.5 Cr, —, NIL."""
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        import math
        return None if math.isnan(float(raw)) else float(raw)

    s = str(raw).strip()
    if not _A_DIGIT.search(s):
        return None

    neg = False
    # Parentheses negative: "(1,234.50)", "$(450)", "( 450 )"
    if s.startswith("(") and s.endswith(")"):
        neg = True
        s = s[1:-1].strip()
    elif re.match(r"^[^\d\-−]*\(.+\)$", s):
        neg = True
        s = s.replace("(", "").replace(")", "").strip()

    s = s.replace("\u2212", "-")  # Unicode minus
    if s.startswith("-"):
        neg = not neg
        s = s[1:].strip()

    # Strip trailing Cr / Dr accounting indicators or %
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"^(rs\.?|inr|usd|eur|gbp|jpy|sgd|aud|cad|chf|₹|\$|€|£|¥)\s*", "", s, flags=re.IGNORECASE)
    s = s.rstrip("%").strip()
    s = s.replace(",", "").replace(" ", "")

    if not s:
        return None
    try:
        val = float(s)
        return -val if neg else val
    except (ValueError, TypeError):
        return None


def _extract_series(rows: List[Line], field: str, width: int) -> Series:
    """The amounts of the first line that gives this field."""
    return next(([*values] for label, values in rows if field in fields_named(label)), [None] * width)


def _result_of(rows: List[Line], field: str, width: int) -> Series:
    """The profits of the first line that gives them. "Loss before tax" may give its losses with or without a minus."""
    label, values = next((line for line in rows if field in fields_named(line[0])), ("", [None] * width))
    is_without_minus = _any([_LOSS], label) and not _any([_PROFIT], label) and all((value or 0) >= 0 for value in values)
    return [-value if value else value for value in values] if is_without_minus else [*values]


def _cash_from_operations(rows: List[Line]) -> Optional[Series]:
    lines = [(label, values) for label, values in rows if "cfo" in fields_named(label)]
    return next((values for pattern in _CASH_FROM_OPERATIONS for label, values in lines if re.search(pattern, label)), None)


def _tax_charge(tax: Optional[float], before: Optional[float], after: Optional[float]) -> Optional[float]:
    """The tax as a cost, and below zero as a credit, whichever sign the file gives its costs: the profits before and after it show that."""
    if tax is None or before is None or after is None:
        return None if tax is None else abs(tax)
    return min(abs(tax), -abs(tax), key=lambda charge: abs(before - charge - after))


def _row_values(row: Any, period_cols: List[str]) -> List[Optional[float]]:
    cells = (row.get(col) for col in period_cols)
    return [_parse_financial_number(c.iloc[0] if isinstance(c, pd.Series) else c) for c in cells]


def _labels(df: pd.DataFrame) -> pd.Series:
    return df[df.columns[0]].fillna("").astype(str) if len(df.columns) else pd.Series(dtype=str)


def named_rows(df: pd.DataFrame, period_cols: List[str]) -> List[Line]:
    """The lines with an amount. A row of amounts with no text at all is a subtotal of the rows above it."""
    has_text = df.drop(columns=period_cols, errors="ignore").notna().any(axis=1)
    amounts = [_row_values(row, period_cols) for _, row in df.iterrows()]
    rows = [(label.lower().strip(), values) for label, named, values in zip(_labels(df), has_text, amounts)
            if named and any(v is not None for v in values)]
    # The total of a trial balance is not that of the assets.
    return rows if df.attrs.get("_tb_pivoted") else _with_named_totals(rows)


def is_operating_cost(label: str) -> bool:
    return _any(_OPERATING_COST_PATTERNS, label) and not _any(_NOT_A_COST, label) and not is_measure(label) and not names_other_income(label)


def names_a_line(text: str) -> bool:
    """Whether this is the name of a line of accounts, such as "Trade receivables" or "Salaries"."""
    return is_operating_cost(text.lower()) or bool(fields_named(text))


def _total_or_parts(rows: List[Line], field: str, total: List[str], parts: List[str]) -> Optional[Series]:
    """The line that gives the whole field, or else its parts added together. None when there are fewer than two parts."""
    lines = [(plain_name(label), values) for label, values in rows if not is_measure(label)]
    lines = [(name, values) for name, values in lines if not _any(_ROW_EXCLUSIONS.get(field, []), name)]
    whole = next((values for name, values in lines if _any(total, name) and not _any(parts, name)), None)
    found = [values for name, values in lines if _any(parts, name)]
    return whole or (add_rows(found, 0) if len(found) > 1 else None)


def _with_named_totals(rows: List[Line]) -> List[Line]:
    """The lines, with a name for the totals of the balance sheet that are called just "Total": both its sides add up to the same."""
    fields = [fields_named(label) for label, _ in rows]
    named = [values for (_, values), found in zip(rows, fields) if not found.isdisjoint(_SIDES)]
    missing = [name for field, name in _SIDES.items() if not any(field in found for found in fields)]
    totals, below_a_balance = [], False
    for place, ((label, _), found) in enumerate(zip(rows, fields)):
        if below_a_balance and _JUST_TOTAL.fullmatch(plain_name(label)):
            totals.append(place)
        below_a_balance = not found.isdisjoint(_BALANCES) if found else below_a_balance
    if not totals or not missing:
        return rows
    whole = named[0] if named else max((rows[place][1] for place in totals), key=lambda values: sum(filter(None, values)))
    sides = [place for place in totals if rows[place][1] == whole]
    balances = [values for (_, values), found in zip(rows, fields) if not found.isdisjoint(_BALANCES)]
    if len(sides) < len(missing) or any((part or 0) > (total or 0) for values in balances for total, part in zip(whole, values)):
        return rows
    names = dict(zip(sides, missing))
    return [(names.get(place, label), values) for place, (label, values) in enumerate(rows)]


def _balance_sheet(rows: List[Line]) -> List[Line]:
    """The lines down to both totals of the balance sheet. The notes below them repeat its lines in detail."""
    ends = [next((place for place, (label, _) in enumerate(rows) if field in fields_named(label)), len(rows))
            for field in _SIDES]
    return rows[:max(ends) + 1]


def _payables_of(rows: List[Line]) -> Optional[Series]:
    """The bills of small enterprises and those of the others added together. None when a line for all of them comes first."""
    sheet = _balance_sheet(rows)
    lines = [place for place, (label, _) in enumerate(sheet) if "payables" in fields_named(label)]
    parts = [place for place in lines if is_part_of_the_bills(sheet[place][0])]
    if not parts or lines[0] != parts[0]:
        return None
    whole = [place for place in lines if place not in parts and plain_name(sheet[place][0]).startswith("total")][:1]
    others_named = any(owed_to_the_others(sheet[place][0]) for place in parts)
    counted = whole or (parts if others_named else without_parts(lines, sheet))
    return add_rows([sheet[place][1] for place in counted], 0)


def _fixed_assets_of(rows: List[Line]) -> Optional[Series]:
    """Equipment, bought intangibles and leased assets added together, whether a file gives them on one line or on several. None when there are none."""
    sheet = _balance_sheet(rows)
    lines = [place for place, (label, _) in enumerate(sheet) if "net_fixed_assets" in fields_named(label)]
    bought = [place for place in lines if names_intangibles(sheet[place][0])]
    leased = [place for place in lines if place not in bought and names_leased_assets(without_what_was_taken_off(sheet[place][0]))]
    others = [place for place in lines if place not in [*bought, *leased]]
    equipment = [place for place in others if not mentions_intangibles(sheet[place][0])]
    both = [place for place in others if place not in equipment]
    beside = [*(bought if equipment or not both else []), *leased]
    owned = both if both and not (bought and equipment) else equipment
    if beside:  # "Fixed assets" may be the total of the equipment and the other assets beside it
        owned = [place for place in owned if names_equipment(sheet[place][0])] or owned
    if owned and includes_leased_assets(sheet[owned[0]][0]):
        beside = [place for place in beside if place not in leased]
    counted = without_parts(sorted([*owned[:1], *beside]), sheet)
    added = add_rows([sheet[place][1] for place in counted if place not in owned], 0)
    if not owned or not added:
        return sheet[owned[0]][1] if owned else added or None
    return [None if amount is None else amount + (more or 0.0) for amount, more in zip(sheet[owned[0]][1], added)]


def _income_beside_sales(rows: List[Line]) -> List[Line]:
    """The lines from the first other income down to the profit it is part of. A cash flow statement gives such income below the profit, with no sales above it."""
    profits = [place for place, (label, _) in enumerate(rows) if not fields_named(label).isdisjoint(("pbt", "pat"))]
    for start, end in zip([0, *profits], [*profits, len(rows)]):
        statement = dropwhile(lambda line: start > 0 and not names_sales(line[0]), rows[start:end])
        if lines := list(dropwhile(lambda line: not names_other_income(line[0]), (line for line in statement if not names_sales(line[0])))):
            return lines
    return [line for line in rows if names_all_other_income(line[0])][:1]


def _charges_and_other_income(rows: List[Line], results: Mapping[str, Series], costs: List[Series]) -> Tuple[Series, Series, Series]:
    """The depreciation, the interest and the other income of the year, each with all of its lines. The interest of a cash flow statement below the profit is not one of them."""
    none = Reading([[None] * len(results["pbt"])], [None] * len(results["pbt"]))
    wear, paid = (next((place for place, (label, _) in enumerate(rows) if field in fields_named(label)), None) for field in ("depreciation", "interest"))
    end = next((place for place in range(paid or 0, len(rows)) if not fields_named(rows[place][0]).isdisjoint(("pbt", "pat"))), (paid or 0) + 1)
    interest = none if paid is None else interest_given(rows[paid:end], lambda label: "interest" in fields_named(label))
    beside, totals = _income_beside_sales(rows), [amounts for label, amounts in rows if names_sales(label)]
    return as_the_profit_shows(none if wear is None else depreciation_given(rows, wear), interest, other_income_given(beside) if beside else none, results,
                               [results["cogs"], *costs], totals)


def _debt_of(rows: List[Line]) -> Optional[Series]:
    """The line for all borrowings, or else the borrowings of every kind added together, and the leases. None when there are none."""
    sheet = _balance_sheet(rows)
    lines = [place for place, (label, _) in enumerate(sheet) if "debt" in fields_named(label)]
    whole = [place for place in lines if _any(_DEBT_TOTAL, sheet[place][0])][:1]
    if whole and "debt" not in sheet[whole[0]][0]:  # "Total borrowings" may leave the leases out
        whole = without_parts([*whole, *(place for place in lines if _any(_LEASES, sheet[place][0]))], sheet)
    gross = [place for place in lines if "net debt" not in sheet[place][0]]
    counted = whole or without_parts(gross or lines, sheet)
    return add_rows([sheet[place][1] for place in counted], 0) or None


def _operating_cost_rows(rows: List[Line]) -> List[Line]:
    """The operating cost lines, without a summary line that repeats the ones beside it."""
    found = [(label, values) for label, values in rows if is_operating_cost(label)]
    detail = [(label, values) for label, values in found if not _any(_COST_SUMMARY, label)]
    return detail or found


def pivot_trial_balance(df: pd.DataFrame) -> pd.DataFrame:
    """
    Detects Debit/Credit Trial Balance tables (e.g. Account Code, Account Name,
    Account Type, Debit, Credit) and pivots them into a canonical
    [Particulars, Current year] DataFrame compatible with _extract_series & CoAMappingAgent.
    """
    if df is None or df.empty or len(df.columns) < 3:
        return df

    cols_lower = {str(c).strip().lower(): c for c in df.columns}
    debit_col = next((orig for low, orig in cols_lower.items() if "debit" in low or low == "dr"), None)
    credit_col = next((orig for low, orig in cols_lower.items() if "credit" in low or low == "cr"), None)
    if debit_col is None or credit_col is None:
        return df

    name_col = next(
        (
            orig
            for low, orig in cols_lower.items()
            if any(k in low for k in ("account name", "particular", "ledger", "description", "account"))
            and "code" not in low
            and "type" not in low
        ),
        next((c for c in df.columns[1::-1] if c not in (debit_col, credit_col)), df.columns[0]),
    )

    rows = []
    for _, row in df.iterrows():
        label = str(row.get(name_col, "")).strip()
        if not label or label.lower() in {"nan", "none"}:
            continue
        dr = _parse_financial_number(row.get(debit_col)) or 0.0
        cr = _parse_financial_number(row.get(credit_col)) or 0.0
        val = cr if abs(cr) > abs(dr) else dr
        rows.append({"Particulars": label, "Current year": val})

    if not rows:
        return df
    out = pd.DataFrame(rows)
    out.attrs = dict(getattr(df, "attrs", {}))
    out.attrs["_tb_pivoted"] = True
    return out


def _derive_lease_standard(standard: str) -> str:
    mapping = {
        "IND_AS": "IND_AS_116",
        "IFRS":   "IFRS_16",
        "US_GAAP": "ASC_842",
        "INDIAN_GAAP": "AS_19",
        "STARTUP_MIS": "IND_AS_116",
    }
    return mapping.get(standard, "IND_AS_116")


def _derive_revenue_standard(standard: str) -> str:
    mapping = {
        "IND_AS": "IND_AS_115",
        "IFRS":   "IFRS_15",
        "US_GAAP": "ASC_606",
        "INDIAN_GAAP": "AS_9",
        "STARTUP_MIS": "IND_AS_115",
    }
    return mapping.get(standard, "IND_AS_115")


# ---------------------------------------------------------------------------
# Main normalizer
# ---------------------------------------------------------------------------

class DataNormalizer:
    """
    Converts a raw financial DataFrame + detection results into a
    NormalizedFinancials Pydantic instance with canonical field names.
    """

    def normalize(
        self,
        raw_df: pd.DataFrame,
        detection_result: Dict[str, Any],
    ) -> NormalizedFinancials:
        """
        Parameters
        ----------
        raw_df : pd.DataFrame
            Raw table with row labels in the first column and period
            values in subsequent columns.
        detection_result : dict
            Merged output from StandardDetector methods:
            {standard, currency, unit, multiplier, fy_end_month,
             periodicity, columns}

        Returns
        -------
        NormalizedFinancials
        """
        raw_df = with_named_suppliers(pivot_trial_balance(raw_df))

        standard      = detection_result.get("standard", "IND_AS")
        currency      = detection_result.get("currency", "INR")
        unit          = detection_result.get("unit")
        multiplier    = detection_result.get("multiplier")
        fy_end_month  = detection_result.get("fy_end_month", 3)
        period_cols   = detection_result.get("columns", [])
        is_startup    = standard == "STARTUP_MIS"

        # If Trial Balance was pivoted, override period_cols to the synthesized period
        if raw_df.attrs.get("_tb_pivoted"):
            period_cols = [str(c) for c in raw_df.columns[1:]]
        elif not period_cols:
            # Fallback: treat all columns except the first as period columns
            period_cols = [str(c) for c in raw_df.columns[1:]]

        # --- Extract all canonical series (regex first, then Agentic CoA fallback) ---
        given, width = named_rows(raw_df, period_cols), len(period_cols)
        rows = at_net_figures(with_operating_leases_named(given))
        replaced = {label for label, _ in given} - {label for label, _ in rows}
        raw_series: Dict[str, List[Optional[float]]] = {
            "revenue": sales_of(rows) or [None] * width,
            **{field_name: _extract_series(rows, field_name, width) for field_name in _ROW_PATTERNS},
        }
        tally_log: List[Dict[str, Any]] = []
        if looks_like_tally(raw_df):
            tally_series, tally_log = map_tally_groups(raw_df, period_cols)
            raw_series.update(tally_series)
        already_mapped = {
            f for f, vals in raw_series.items() if any(v is not None for v in vals)
        }
        labels = _labels(raw_df)
        cost_rows = [] if tally_log else _operating_cost_rows(rows)
        if not tally_log:
            raw_series["cogs"] = _total_or_parts(rows, "cogs", _COGS_TOTAL, _COGS_PARTS) or raw_series["cogs"]
            raw_series["tax"] = _total_or_parts(rows, "tax", _TAX_TOTAL, _TAX_PARTS) or raw_series["tax"]
            raw_series["cash"] = cash_held(_balance_sheet(rows)) or raw_series["cash"]
            raw_series["net_fixed_assets"] = _fixed_assets_of(rows) or raw_series["net_fixed_assets"]
            raw_series["debt"] = _debt_of(rows) or raw_series["debt"]
            raw_series["payables"] = _payables_of(rows) or raw_series["payables"]
            raw_series["cfo"] = _cash_from_operations(rows) or raw_series["cfo"]
            raw_series.update({field: _result_of(rows, field, width) for field in ("pbt", "pat")})
            charges = _charges_and_other_income(rows, raw_series, [values for _, values in cost_rows])
            raw_series.update(zip(("depreciation", "interest", "other_income"), charges))
        # One row, one meaning: the label mapper only sees rows that are not placed yet.
        def is_placed(label: str) -> bool:
            return label in replaced or is_operating_cost(label) or _any([*_COGS_PARTS, *_CHANGES], label) or is_measure(label) or lowers_sales(
                label) or not already_mapped.isdisjoint(fields_named(label))

        is_open = ~labels.str.lower().str.strip().map(is_placed).astype(bool)
        agent_series, coa_report = CoAMappingAgent().map_unmatched_rows(
            raw_df if tally_log else raw_df[is_open], period_cols, already_mapped
        )
        if cost_rows:
            coa_report = {**coa_report, "mappings": [*coa_report.get("mappings", []), *(
                {"raw_label": label, "canonical_field": "operating_costs", "confidence": 1.0, "method": "cost_line"}
                for label, _ in cost_rows)]}
        placed = {str(m["raw_label"]).lower().strip() for m in coa_report.get("mappings", [])}
        unplaced = [label for label, _ in rows if label not in placed and not _any([*_NO_AMOUNT_ROWS, *_COGS_PARTS], label)
                    and not (_any(_BALANCE_ROWS, label) and not _any(_COST_WORDS, label))
                    and not (is_measure(label) or lowers_sales(label) or fields_named(label))]
        # An unrecognised line may be a cost, so the listed costs cannot be called complete.
        operating_costs = [None] * width if unplaced else add_rows([v for _, v in cost_rows], width)
        operating_costs = [abs(v) if v is not None else None for v in operating_costs]
        for field_name, vals in agent_series.items():
            raw_series[field_name] = vals
        if tally_log:
            tally_labels = {item["raw_label"] for item in tally_log}
            coa_report = {
                **coa_report,
                "source_system": "tally",
                "mappings": tally_log + list(coa_report.get("mappings", [])),
                "unmapped_labels": [
                    lbl for lbl in coa_report.get("unmapped_labels", []) if lbl not in tally_labels
                ],
            }

        def get(field: str) -> List[Optional[float]]:
            return raw_series.get(field, [None] * len(period_cols))

        revenue       = get("revenue")
        cogs          = get("cogs")
        gross_profit  = get("gross_profit")
        ebitda        = get("ebitda")
        depreciation  = get("depreciation")
        ebit          = get("ebit")
        interest      = get("interest")
        pbt           = get("pbt")
        tax           = get("tax")
        pat           = get("pat")

        # Normalize negative expense sign conventions (e.g. "(600)" for COGS/D&A/Interest/Tax)
        if any((r or 0) > 0 for r in revenue):
            cogs = [abs(v) if v is not None else None for v in cogs]
            depreciation = [abs(v) if v is not None else None for v in depreciation]
            interest = [abs(v) if v is not None else None for v in interest]
            tax = [_tax_charge(*year) for year in zip(tax, pbt, pat)]

        # Derive gross_profit if missing
        if all(v is None for v in gross_profit):
            gross_profit = [
                (r - c) if (r is not None and c is not None) else None
                for r, c in zip(revenue, cogs)
            ]

        cash              = get("cash")
        receivables       = get("receivables")
        inventory         = get("inventory")
        net_fixed_assets  = get("net_fixed_assets")
        other_assets      = get("other_assets")
        total_assets      = get("total_assets")
        payables          = get("payables")
        debt              = get("debt")
        other_liabilities = get("other_liabilities")
        share_capital     = get("share_capital")
        retained_earnings = get("retained_earnings")
        total_equity      = get("total_equity")
        total_liab_equity = get("total_liab_equity")

        cfo               = get("cfo")
        cfi               = get("cfi")
        cff               = get("cff")
        net_change_in_cash = get("net_change_in_cash")
        opening_cash      = get("opening_cash")
        closing_cash      = get("closing_cash")

        dividends         = get("dividends")
        capex             = get("capex")

        # --- Automatic Balance Sheet Invariant Reconciliation ---
        # Ensures other_assets and other_liabilities balance with reported total_assets / total_liab_equity
        for i in range(len(period_cols)):
            ta = total_assets[i] if i < len(total_assets) else None
            c = cash[i] if i < len(cash) else 0.0
            r = receivables[i] if i < len(receivables) else 0.0
            inv = inventory[i] if i < len(inventory) else 0.0
            nf = net_fixed_assets[i] if i < len(net_fixed_assets) else 0.0
            oa = other_assets[i] if i < len(other_assets) else None

            non_other_assets = (c or 0.0) + (r or 0.0) + (inv or 0.0) + (nf or 0.0)
            if ta is not None and (oa is None or abs((non_other_assets + (oa or 0.0)) - ta) > 1e-2):
                other_assets[i] = round(ta - non_other_assets, 2)

            tle = total_liab_equity[i] if i < len(total_liab_equity) else (ta if ta is not None else None)
            p = payables[i] if i < len(payables) else 0.0
            d = debt[i] if i < len(debt) else 0.0
            sc = share_capital[i] if i < len(share_capital) else 0.0
            re = retained_earnings[i] if i < len(retained_earnings) else 0.0
            ol = other_liabilities[i] if i < len(other_liabilities) else None

            non_other_liab = (p or 0.0) + (d or 0.0) + (sc or 0.0) + (re or 0.0)
            if tle is not None and (ol is None or abs((non_other_liab + (ol or 0.0)) - tle) > 1e-2):
                other_liabilities[i] = round(tle - non_other_liab, 2)

        return NormalizedFinancials(
            standard=standard,
            currency=currency,
            unit=unit,
            currency_named=detection_result.get("currency_named", True),
            multiplier=multiplier,
            fiscal_year_end=fy_end_month,
            periods=[str(c) for c in period_cols],
            revenue=revenue,
            cogs=cogs,
            operating_costs=operating_costs,
            other_income=get("other_income"),
            gross_profit=gross_profit,
            ebitda=ebitda,
            depreciation=depreciation,
            ebit=ebit,
            interest=interest,
            pbt=pbt,
            tax=tax,
            pat=pat,
            cash=cash,
            receivables=receivables,
            inventory=inventory,
            net_fixed_assets=net_fixed_assets,
            other_assets=other_assets,
            total_assets=total_assets,
            payables=payables,
            debt=debt,
            other_liabilities=other_liabilities,
            share_capital=share_capital,
            retained_earnings=retained_earnings,
            total_equity=total_equity,
            total_liab_equity=total_liab_equity,
            cfo=cfo,
            cfi=cfi,
            cff=cff,
            net_change_in_cash=net_change_in_cash,
            opening_cash=opening_cash,
            closing_cash=closing_cash,
            dividends=dividends,
            capex=capex,
            is_startup=is_startup,
            lease_standard=_derive_lease_standard(standard),
            revenue_standard=_derive_revenue_standard(standard),
            lease_adjustment_applied=False,    # pass-through flag
            revenue_adjustment_applied=False,  # pass-through flag
            coa_mapping_report=coa_report,
            history_notes=list(raw_df.attrs.get("notes", [])),
        )
