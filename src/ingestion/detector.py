"""
StandardDetector: heuristics-based detection of accounting standard,
currency/unit, and fiscal-year configuration from a raw DataFrame.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List

import pandas as pd

from financial_engine.core.fiscal_years import names_this_or_last_year, time_order, year_end


# ---------------------------------------------------------------------------
# Keyword catalogs
# ---------------------------------------------------------------------------

# Schedule-III / Ind AS headers (Balance Sheet & P&L line names from Companies Act 2013)
_IND_AS_KEYWORDS = {
    "other equity", "other comprehensive income", "oci",
    "property plant and equipment", "right-of-use", "right of use",
    "lease liability", "ind as", "schedule iii", "schedule-iii",
    "deferred tax liability", "deferred tax asset",
    "other financial liabilities", "other financial assets",
    "non-controlling interest", "minority interest",
    "exceptional items", "revenue from operations",
    "cost of materials consumed", "employee benefit expense",
    "finance costs", "depreciation and amortisation",
    "trade receivables", "trade payables", "sundry creditors", "sundry debtors",
    "tally", "tallyprime", "zoho books", "equity share capital",
}

# Classic Indian GAAP (pre-Ind AS, Companies Act 1956 / AS series)
_INDIAN_GAAP_KEYWORDS = {
    "share capital", "reserves and surplus", "secured loans",
    "unsecured loans", "net block", "capital work-in-progress",
    "preliminary expenses", "miscellaneous expenditure",
    "deferred revenue expenditure", "as 15", "as 22",
    "profit and loss account",  # balance sheet exhibit
}

# IFRS keywords
_IFRS_KEYWORDS = {
    "ifrs", "ias", "other components of equity",
    "finance lease obligation", "investment property",
    "biological assets", "hyperinflationary",
    "functional currency", "translation reserve",
}

# US GAAP keywords
_US_GAAP_KEYWORDS = {
    "us_gaap", "us-gaap", "us gaap", "sec", "edgar", "sec edgar",
    "common stock", "additional paid-in capital", "apic",
    "treasury stock", "accumulated other comprehensive loss",
    "aoci", "gaap", "asc 606", "asc 842",
    "cost of goods sold", "selling general and administrative",
    "sg&a", "diluted eps", "basic eps",
    "10-k", "10-q", "10k", "10q",
}

# Startup / MIS keywords
_STARTUP_KEYWORDS = {
    "arr", "mrr", "gmv", "take rate", "burn rate", "runway",
    "cac", "ltv", "nrr", "net revenue retention",
    "monthly active users", "mau", "dau",
    "unit economics", "cohort",
}

# Currency symbols / patterns (specific $-prefixed currencies before generic $)
_CURRENCY_PATTERNS = {
    "INR": [r"₹", r"\binr\b", r"\brs\.?\b", r"\brupee"],
    "SGD": [r"\bsgd\b", r"\bs\$", r"\bsingapore dollar"],
    "HKD": [r"\bhkd\b", r"\bhk\$", r"\bhong kong dollar"],
    "AUD": [r"\baud\b", r"\bau?\$", r"\baustralian dollar"],
    "CAD": [r"\bcad\b", r"\bca?\$", r"\bcanadian dollar"],
    "CHF": [r"\bchf\b", r"\bswiss franc"],
    "CNY": [r"\bcny\b", r"\brmb\b", r"\byuan\b"],
    "JPY": [r"¥", r"\bjpy\b", r"\byen\b"],
    "EUR": [r"€", r"\beur\b", r"\beuro"],
    "GBP": [r"£", r"\bgbp\b", r"\bpound"],
    "USD": [r"\bus\$", r"\busd\b", r"\bus dollar", r"\$", r"\bdollar"],
}

_INDIA_EXCLUSIVE_KEYWORDS = {
    "ind as", "schedule iii", "schedule-iii",
    "sundry creditors", "sundry debtors",
    "tally", "tallyprime", "zoho books",
    "crore", "lakh", "indian gaap",
}

# Unit patterns → (unit name, multiplier vs base currency)
_UNIT_PATTERNS = [
    (r"\bcrore", "Crores", 1e7),
    (r"\blakh",  "Lakhs",  1e5),
    (r"\b(billions?|bn|bio)\b", "Billions", 1e9),
    (r"\b(millions?|mn|mio)\b", "Millions", 1e6),
    (r"\bthousand", "Thousands", 1e3),
]

# Month-name → month-number for fiscal year end detection
_MONTH_MAP = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}

# Columns of numbers that are not amounts: "Note No.", "Sr. No.", "Schedule", "GL Code".
_REFERENCE_COLUMN = re.compile(r"^\W*(?:notes?|sch(?:edule)?|ref(?:erence)?|s(?:e?r|l)?\.?\s*no|serial|(?:\w+\s+)?code)\b", re.IGNORECASE)


def _flatten_text(df: pd.DataFrame) -> str:
    """Collapse all header and cell text to a single lower-case string."""
    parts: List[str] = []
    # Include metadata attributes if present (e.g. banner / title text from ERP extracts)
    if hasattr(df, "attrs"):
        for v in df.attrs.values():
            if isinstance(v, str):
                parts.append(v)
            elif isinstance(v, (list, tuple)):
                parts.extend([str(x) for x in v])
    # Column names
    for col in df.columns:
        parts.append(str(col))
    # First column (row labels) + all string cells
    for col in df.columns:
        for val in df[col]:
            if isinstance(val, str):
                parts.append(val)
    return " ".join(parts).lower()


def _score_keywords(text: str, keywords: set) -> int:
    return sum(1 for kw in keywords if kw in text)


def _detect_currency_from_text(text: str) -> str | None:
    """Return the first matched ISO currency code from flattened text, or None."""
    for curr, patterns in _CURRENCY_PATTERNS.items():
        if any(re.search(p, text, re.IGNORECASE) for p in patterns):
            return curr
    return None


def _has_non_indian_fiscal_or_unit_hints(text: str) -> bool:
    """Check for non-Indian unit or calendar-year fiscal indicators."""
    has_intl_unit = bool(re.search(r"\b(millions?|billions?|mn|bn)\b", text, re.IGNORECASE))
    has_indian_marker = bool(re.search(r"\b(crores?|lakhs?|inr|rupees?|rs\.?)\b|₹", text, re.IGNORECASE))
    has_dec_fy = bool(re.search(r"\b(dec|december)\b", text, re.IGNORECASE))
    return (has_intl_unit or has_dec_fy) and not has_indian_marker


def _infer_non_indian_standard(currency: str | None, text: str) -> str:
    """Infer US_GAAP or IFRS when non-Indian currency/fiscal signals are present."""
    if currency in ("USD", "CAD"):
        return "US_GAAP"
    if currency in ("EUR", "GBP", "JPY", "CNY", "CHF", "SGD", "HKD", "AUD"):
        return "IFRS"
    if _has_non_indian_fiscal_or_unit_hints(text):
        return "IFRS"
    return "IND_AS"


class StandardDetector:
    """
    Detects accounting standard, currency/unit, and fiscal-year config
    from a raw pandas DataFrame representing financial statements.
    """

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def detect_accounting_standard(self, df: pd.DataFrame) -> str:
        """
        Returns one of: "IND_AS", "INDIAN_GAAP", "IFRS", "US_GAAP", "STARTUP_MIS"
        Uses keyword scoring on all text in the dataframe.
        """
        text = _flatten_text(df)

        scores: Dict[str, int] = {
            "STARTUP_MIS":  _score_keywords(text, _STARTUP_KEYWORDS),
            "IND_AS":       _score_keywords(text, _IND_AS_KEYWORDS),
            "INDIAN_GAAP":  _score_keywords(text, _INDIAN_GAAP_KEYWORDS),
            "IFRS":         _score_keywords(text, _IFRS_KEYWORDS),
            "US_GAAP":      _score_keywords(text, _US_GAAP_KEYWORDS),
        }

        # Startup detection wins outright if any startup KPIs found
        if scores["STARTUP_MIS"] >= 1:
            return "STARTUP_MIS"

        # Explicit standard declaration override
        if "us_gaap" in text or "us gaap" in text or "sec edgar" in text:
            return "US_GAAP"
        if "ind as" in text or "schedule iii" in text or "schedule-iii" in text:
            return "IND_AS"
        if "ifrs" in text or re.search(r"\bias\b", text):
            return "IFRS"
        if "indian gaap" in text or "as 15" in text or "as 22" in text:
            return "INDIAN_GAAP"

        currency = _detect_currency_from_text(text)
        best = max(scores, key=lambda k: scores[k])
        if scores[best] == 0:
            return _infer_non_indian_standard(currency, text)

        # Ind AS shares many line-item terms with IFRS; avoid misclassifying non-INR statements
        if (
            best == "IND_AS"
            and currency not in (None, "INR")
            and not any(kw in text for kw in _INDIA_EXCLUSIVE_KEYWORDS)
        ):
            if scores["US_GAAP"] > 0 or scores["IFRS"] > 0:
                return "US_GAAP" if scores["US_GAAP"] >= scores["IFRS"] else "IFRS"
            return _infer_non_indian_standard(currency, text)

        return best

    def detect_currency_unit(self, df: pd.DataFrame) -> Dict[str, Any]:
        """
        Returns:
            {
                "currency":   str,    # e.g. "INR" | "USD" | "EUR" | "GBP" | "JPY" | "CHF" | "SGD" | "HKD" | "AUD" | "CAD"
                "unit":       "Thousands" | "Lakhs" | "Crores" | "Millions" | "Billions",
                "multiplier": float,  # number of base currency units per reported unit
                "currency_named", "unit_named": bool  # False when the file does not say and it is assumed
            }
        """
        text = _flatten_text(df)

        # Detect currency
        currency = _detect_currency_from_text(text)
        currency_named = currency is not None
        if currency is None:
            if _score_keywords(text, _US_GAAP_KEYWORDS) >= 1:
                currency = "USD"
            else:
                currency = "INR"  # default for Indian context

        # Detect unit
        unit = None
        multiplier = None
        for pattern, unit_name, mult in _UNIT_PATTERNS:
            if re.search(pattern, text, re.IGNORECASE):
                unit = unit_name
                multiplier = mult
                break

        unit_named = unit is not None
        if unit is None:
            if currency != "INR" or _has_non_indian_fiscal_or_unit_hints(text):
                unit = "Millions"
                multiplier = 1e6
            else:
                unit = "Crores"
                multiplier = 1e7

        return {"currency": currency, "unit": unit, "multiplier": multiplier,
                "currency_named": currency_named, "unit_named": unit_named}

    def detect_fiscal_year(self, df: pd.DataFrame) -> Dict[str, Any]:
        """
        Returns:
            {
                "fy_end_month": int,            # e.g. 3 for March (Indian FY), 12 for Dec (US/IFRS)
                "periodicity":  "Annual" | "Quarterly" | "Monthly",
                "columns":      list[str]       # detected period column headers, oldest year first
            }
        """
        columns = [str(c) for c in df.columns]
        col_text = " ".join(columns).lower()

        # Detect periodicity
        if re.search(r"\bq[1-4]\b|quarter", col_text, re.IGNORECASE):
            periodicity = "Quarterly"
        elif re.search(r"\bjan\b|\bfeb\b|\bapr\b|\bjul\b|\boct\b|month", col_text, re.IGNORECASE):
            periodicity = "Monthly"
        else:
            periodicity = "Annual"

        # Detect fiscal year end month from column headers like "FY24", "Mar-24", "Dec-23"
        fy_end_month = 3  # Indian default = March
        explicit_month_found = False

        # Look for month names in columns
        for col in columns:
            col_lower = col.lower()
            for month_str, month_num in _MONTH_MAP.items():
                if month_str in col_lower:
                    fy_end_month = month_num
                    explicit_month_found = True
                    break

        # US / calendar-year companies typically end in December
        if re.search(r"\bdec\b", col_text):
            fy_end_month = 12
            explicit_month_found = True
        elif re.search(r"\bmar\b", col_text):
            fy_end_month = 3
            explicit_month_found = True
        elif re.search(r"\bjun\b", col_text):
            fy_end_month = 6
            explicit_month_found = True
        elif re.search(r"\bsep\b", col_text):
            fy_end_month = 9
            explicit_month_found = True

        # When headers have no explicit month (e.g. "FY2023", "2024"), infer from currency/standard
        if not explicit_month_found:
            text = _flatten_text(df)
            currency = _detect_currency_from_text(text)
            is_non_indian_std = (
                _score_keywords(text, _US_GAAP_KEYWORDS) >= 1
                or _score_keywords(text, _IFRS_KEYWORDS) >= 1
            ) and not any(kw in text for kw in _INDIA_EXCLUSIVE_KEYWORDS)
            if (currency is not None and currency != "INR") or is_non_indian_std or _has_non_indian_fiscal_or_unit_hints(text):
                fy_end_month = 12

        # Period columns: columns that look like years or FY labels or calendar dates
        date_pattern = re.compile(
            r"(fy\s*\d{2,4}|20\d{2}|19\d{2}|q[1-4]|\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[-/\s]?\d{2,4}|\d{1,2}[-/](mar|dec|jun|sep|\d{1,2})[-/]\d{2,4})",
            re.IGNORECASE
        )
        period_cols = [c for c in columns if date_pattern.search(c) or year_end(c) is not None]
        if not period_cols:
            # No heading names a year. The first column holds the labels, and note or serial numbers are not amounts.
            figures = [c for c in columns[1:] if not _REFERENCE_COLUMN.search(c)]
            period_cols = [c for c in figures if names_this_or_last_year(c)] or figures

        return {
            "fy_end_month": fy_end_month,
            "periodicity": periodicity,
            "columns": [period_cols[i] for i in time_order(period_cols)],
        }
