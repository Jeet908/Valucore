"""
DataNormalizer: maps raw financial DataFrame rows to a canonical
NormalizedFinancials Pydantic model, regardless of accounting standard.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

import pandas as pd
from pydantic import BaseModel, Field

from src.ingestion.coa_agent import CoAMappingAgent
from src.ingestion.tally_groups import looks_like_tally, map_tally_groups


# ---------------------------------------------------------------------------
# Pydantic output model
# ---------------------------------------------------------------------------

class NormalizedFinancials(BaseModel):
    """Canonical representation of financial statements after normalization."""

    # --- Detection metadata ---
    standard: str = ""
    currency: str = "INR"
    unit: str = "Crores"
    # False when the file does not say, so the figure above is assumed
    currency_named: bool = True
    unit_named: bool = True
    multiplier: float = 1e7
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
    history_notes: List[str] = Field(default_factory=list)  # how missing lines were worked out


# ---------------------------------------------------------------------------
# Row-label matching helpers
# ---------------------------------------------------------------------------

# Maps canonical field names → lists of regex patterns that match row labels
_ROW_PATTERNS: Dict[str, List[str]] = {
    # Income Statement
    "revenue":        [r"revenue from operations", r"gross turnover", r"total revenue",
                       r"operating revenue", r"sales accounts", r"revenue", r"net sales",
                       r"total income", r"net revenue", r"turnover", r"\bgmv\b", r"\barr\b", r"\bmrr\b"],
    "cogs":           [r"cost of materials consumed", r"purchase of stock-in-trade",
                       r"changes in inventories", r"cost of (goods|revenue|sales)",
                       r"material cost", r"cost of material", r"\bcogs\b", r"direct cost"],
    "gross_profit":   [r"gross profit", r"gross margin"],
    "ebitda":         [r"\bebitda\b", r"\bpbdit", r"before interest,? tax(es)?,? (and |& )?(depreciation|d&a)",
                       r"operating profit before depreciation"],
    "depreciation":   [r"depreciation (and|&) amortis", r"depreciation (and|&) amortiz",
                       r"depreciation", r"amortis", r"amortiz", r"\bda\b"],
    "ebit":           [r"\bebit\b", r"operating profit", r"profit from operations", r"operating income",
                       r"\bpbit\b", r"before interest (and|&) tax"],
    "interest":       [r"finance costs?", r"interest (expense|cost|paid)", r"borrowing cost", r"interest on", r"^interest$"],
    "other_income":   [r"other income", r"interest (income|received)", r"non-?operating income"],
    "pbt":            [r"profit before exceptional items (and|&) tax", r"profit before tax",
                       r"\bpbt\b", r"\bebt\b", r"(profit|loss|income|earnings|surplus)\b.*\bbefore\b.*\btax", r"pre-?tax (income|profit)"],
    "tax":            [r"tax expenses?", r"provision for (income )?tax", r"income tax( expense)?",
                       r"current tax", r"deferred tax", r"\btax\b"],
    "pat":            [r"profit for the (year|period)", r"profit / \(loss\) for the period",
                       r"profit after tax", r"\bpat\b", r"net (profit|income|loss)", r"net earnings"],

    # Balance Sheet – Assets
    "cash":           [r"cash and bank balances?", r"cash and cash equiv", r"balances with banks",
                       r"bank balance", r"\bcash\b", r"(checking|savings) account"],
    "receivables":    [r"trade receivables?", r"accounts receiv", r"sundry debtors?", r"debtors"],
    "inventory":      [r"^inventories$", r"inventories", r"\binventor", r"stock-in-trade", r"\bstock\b"],
    "net_fixed_assets": [r"property, plant and equipment", r"property plant", r"net (fixed asset|block|property)",
                          r"\bppe\b", r"net ppe", r"tangible asset", r"fixed assets?"],
    "other_assets":   [r"other.*asset", r"other non-current", r"other current",
                       r"loans and advances", r"other financial asset", r"capital work-in-progress",
                       r"cwip", r"intangible"],
    "total_assets":   [r"total (non-current and current )?assets?"],

    # Balance Sheet – L&E
    "payables":       [r"trade payables?", r"accounts payable", r"sundry creditors?", r"creditors"],
    "debt":           [r"borrowings?", r"long-term borrowings?", r"short-term borrowings?",
                       r"long term debt", r"\bdebt\b", r"notes payable", r"secured loan", r"unsecured loan", r"term loan", r"bank loan",
                       r"finance lease", r"debt obligations?"],
    "other_liabilities": [r"other.*liabilit", r"other non-current", r"other current",
                           r"provisions", r"deferred liabilit", r"deferred tax liabilit"],
    "share_capital":  [r"equity share capital", r"share capital", r"common stock", r"paid.up capital"],
    "retained_earnings": [r"other equity", r"reserves and surplus", r"retained earning",
                           r"profit and loss (account|reserve)", r"accumulated (profit|deficit|other)"],
    "total_equity":   [r"total equity", r"shareholders.? funds", r"shareholders.? equity",
                       r"stockholders.? equity", r"net worth"],
    "total_liab_equity": [r"total equity and liabilities", r"total liabilities and (shareholders.? |stockholders.? )?equity"],

    # Cash Flow
    "cfo":            [r"(cash|net cash).*(operat)", r"operating activities"],
    "cfi":            [r"(cash|net cash).*(invest)", r"investing activities"],
    "cff":            [r"(cash|net cash).*(financ)", r"financing activities"],
    "net_change_in_cash": [r"net (change|increase|decrease) in cash",
                            r"net cash (increase|decrease|generated|used)"],
    "opening_cash":   [r"opening (cash|balance)", r"cash at (beginning|start)"],
    "closing_cash":   [r"closing (cash|balance)", r"cash at (end|close)"],

    # Other
    "dividends":      [r"dividend"],
    "capex":          [r"capex", r"capital expenditure", r"purchase of (ppe|fixed asset|property)"],
}


_ROW_EXCLUSIONS: Dict[str, List[str]] = {
    "revenue": [r"cost of", r"deferred", r"unearned", r"unbilled", r"other income"],
    "ebit": [r"ebitda", r"deprec", r"other operating income"],
    "depreciation": [r"ebitda", r"before", r"accumulated", r"d&a\)"],
    "interest": [r"before", r"income", r"received", r"receivable", r"payable", r"accrued", r"controlling", r"minority"],
    "pbt": [r"interest", r"deprec"],
    "pat": [r"before"],
    "tax": [r"before.*tax", r"after.*tax", r"net of tax", r"\bpbt\b", r"pre-?tax", r"\bebt\b", r"ebitda", r"\bebit\b",
            r"tax.*(asset|liabilit|payable|receivable)"],
    "inventory": [r"changes? in inventor", r"increase.*inventor", r"decrease.*inventor", r"purchase",
                  r"(common|preferred|treasury|capital) stock"],
    "debt": [r"loans and advances", r"interest"],
}

# Lines that together make up the cost of goods sold when no single line gives it.
_COGS_TOTAL = [r"cost of (goods|revenue|sales)", r"\bcogs\b"]
_TAX_TOTAL = [r"tax expense", r"provision for", r"^(income )?tax(es)?$", r"income tax"]
_TAX_PARTS = [r"^current tax", r"^deferred tax"]
_COGS_PARTS = [r"materials? consumed", r"purchases? of (stock|traded|goods)", r"changes? in inventor"]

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
               r"provision", r"equipment", r"income", r"profit", r"^total", r"reserve"]
_COST_SUMMARY = [r"^(other )?operating (expense|cost)s?$", r"^overheads?$"]
# Rows that are not income-statement lines, so they do not leave a cost unaccounted for.
_NO_AMOUNT_ROWS = [r"^total", r"per share", r"\beps\b", r"\bshares\b", r"number of", r"headcount", r"margin", r"%", r"\bnote\b"]
# Balances the model has no line for. They are not costs either.
_BALANCE_ROWS = [r"\baccount\b", r"\bloans?\b", r"equipment", r"furniture", r"fixtures", r"vehicle", r"machinery", r"building",
                 r"\bland\b", r"goodwill", r"investments?\b", r"\b(gst|vat|tds)\b", r"capital", r"drawings", r"reserve",
                 r"payable", r"receivable", r"prepaid", r"deposit", r"accrued", r"advance", r"asset", r"liabilit"]
_COST_WORDS = [r"expense", r"cost", r"\bhire", r"lease", r"rental", r"maintenance", r"\bfees?\b", r"charge", r"running", r"loss"]


def _match_row(label: str, patterns: List[str], field: str = "") -> bool:
    label_lower = label.lower().strip()
    exclusions = _ROW_EXCLUSIONS.get(field, [])
    if any(re.search(ex, label_lower) for ex in exclusions):
        return False
    return any(re.search(p, label_lower) for p in patterns)


def _parse_financial_number(raw: Any) -> Optional[float]:
    """Parses formatted accounting numbers: $1,234.50, (450.00), ₹2,400, 12.5 Cr, —, NIL."""
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        import math
        return None if math.isnan(float(raw)) else float(raw)

    s = str(raw).strip()
    if not s:
        return None
    low = s.lower()
    if low in {"-", "--", "---", "–", "—", "nan", "none", "null", "nil", "n/a", "na"}:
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


def _extract_series(df: pd.DataFrame, field: str, period_cols: List[str]) -> List[Optional[float]]:
    """
    Scan DataFrame rows for the first row whose first-column label matches
    the field's patterns and contains at least one numeric value.
    """
    patterns = _ROW_PATTERNS.get(field, [])
    if not patterns:
        return [None] * len(period_cols)

    label_col = df.columns[0]
    for _, row in df.iterrows():
        label = str(row.get(label_col, ""))
        if _match_row(label, patterns, field=field):
            vals: List[Optional[float]] = []
            for col in period_cols:
                raw = row.get(col)
                if isinstance(raw, pd.Series):
                    raw = raw.iloc[0]
                vals.append(_parse_financial_number(raw))
            if any(v is not None for v in vals):
                return vals

    return [None] * len(period_cols)


def _row_values(row: Any, period_cols: List[str]) -> List[Optional[float]]:
    cells = (row.get(col) for col in period_cols)
    return [_parse_financial_number(c.iloc[0] if isinstance(c, pd.Series) else c) for c in cells]


def _any(patterns: List[str], label: str) -> bool:
    return any(re.search(p, label) for p in patterns)


def _is_operating_cost(label: str) -> bool:
    return _any(_OPERATING_COST_PATTERNS, label) and not _any(_NOT_A_COST, label)


def _add_rows(rows: List[List[Optional[float]]], width: int) -> List[Optional[float]]:
    """Year totals; a year none of the rows reports stays None."""
    return [sum(v for v in year if v is not None) if any(v is not None for v in year) else None
            for year in (zip(*rows) if rows else [()] * width)]


def _sum_of_parts(
    rows: List[tuple[str, List[Optional[float]]]], total: List[str], parts: List[str], field: str, width: int,
) -> Optional[List[Optional[float]]]:
    """The parts of one line added together, or None when a single line already gives the total."""
    if any(_any(total, label) for label, _ in rows):
        return None
    excluded = [] if field == "cogs" else _ROW_EXCLUSIONS.get(field, [])
    found = [values for label, values in rows if _any(parts, label) and not _any(excluded, label)]
    return _add_rows(found, width) if len(found) > 1 else None


def _operating_cost_rows(rows: List[tuple[str, List[Optional[float]]]]) -> List[tuple[str, List[Optional[float]]]]:
    """The operating cost lines, without a summary line that repeats the ones beside it."""
    found = [(label, values) for label, values in rows if _is_operating_cost(label)]
    detail = [(label, values) for label, values in found if not _any(_COST_SUMMARY, label)]
    return detail or found


def _maybe_pivot_trial_balance(df: pd.DataFrame) -> pd.DataFrame:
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
        df.columns[1] if len(df.columns) > 1 else df.columns[0],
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

    label_col = df.columns[0]
    for _, row in df.iterrows():
        label = str(row.get(label_col, ""))
        if _match_row(label, patterns, field=field):
            vals: List[Optional[float]] = []
            for col in period_cols:
                raw = row.get(col)
                if isinstance(raw, pd.Series):
                    raw = raw.iloc[0]
                vals.append(_parse_financial_number(raw))
            if any(v is not None for v in vals):
                return vals

    return [None] * len(period_cols)


def _maybe_pivot_trial_balance(df: pd.DataFrame) -> pd.DataFrame:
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
        df.columns[1] if len(df.columns) > 1 else df.columns[0],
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
        raw_df = _maybe_pivot_trial_balance(raw_df)

        standard      = detection_result.get("standard", "IND_AS")
        currency      = detection_result.get("currency", "INR")
        unit          = detection_result.get("unit", "Crores")
        multiplier    = detection_result.get("multiplier", 1e7)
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
        raw_series: Dict[str, List[Optional[float]]] = {
            field_name: _extract_series(raw_df, field_name, period_cols)
            for field_name in _ROW_PATTERNS
        }
        tally_log: List[Dict[str, Any]] = []
        if looks_like_tally(raw_df):
            tally_series, tally_log = map_tally_groups(raw_df, period_cols)
            raw_series.update(tally_series)
        already_mapped = {
            f for f, vals in raw_series.items() if any(v is not None for v in vals)
        }
        width = len(period_cols)
        labels = raw_df[raw_df.columns[0]].astype(str) if len(raw_df.columns) else pd.Series(dtype=str)
        rows = [(label.lower().strip(), values)
                for label, values in zip(labels, (_row_values(row, period_cols) for _, row in raw_df.iterrows()))
                if any(v is not None for v in values)]
        cost_rows = [] if tally_log else _operating_cost_rows(rows)
        if not tally_log:
            raw_series["cogs"] = _sum_of_parts(rows, _COGS_TOTAL, _COGS_PARTS, "cogs", width) or raw_series["cogs"]
            raw_series["tax"] = _sum_of_parts(rows, _TAX_TOTAL, _TAX_PARTS, "tax", width) or raw_series["tax"]
        # One row, one meaning: the label mapper only sees rows that are not placed yet.
        def is_placed(label: str) -> bool:
            return _is_operating_cost(label) or _any(_COGS_PARTS, label) or any(
                _match_row(label, _ROW_PATTERNS[f], field=f) for f in already_mapped if f in _ROW_PATTERNS)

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
                    and not any(_match_row(label, p, field=f) for f, p in _ROW_PATTERNS.items())]
        # An unrecognised line may be a cost, so the listed costs cannot be called complete.
        operating_costs = [None] * width if unplaced else _add_rows([v for _, v in cost_rows], width)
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
            tax = [abs(v) if v is not None else None for v in tax]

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
            unit_named=detection_result.get("unit_named", True),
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
        )
