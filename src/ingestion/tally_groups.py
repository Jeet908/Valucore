"""
Tally group mapper.

TallyPrime and Tally ERP 9 export the Balance Sheet and Profit & Loss with
their fixed primary group names ("Sales Accounts", "Sundry Debtors",
"Loans (Liability)", "Cash-in-Hand", ...). Several groups feed one canonical
field (Purchase Accounts + Direct Expenses -> cogs, Cash-in-Hand + Bank
Accounts -> cash), so they are summed here instead of being matched one label
per field by the generic synonym mapper.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

# Tally group (normalised) -> canonical field. Groups sharing a field are summed.
TALLY_GROUP_FIELDS: Dict[str, str] = {
    "sales accounts": "revenue",
    "sales account": "revenue",
    "purchase accounts": "cogs",
    "purchase account": "cogs",
    "direct expenses": "cogs",
    "indirect expenses": "opex",
    "depreciation": "depreciation",
    "interest on loans": "interest",
    "interest paid": "interest",
    "provision for tax": "tax",
    "income tax": "tax",
    "nett profit": "pat",
    "net profit": "pat",
    "capital account": "share_capital",
    "share capital": "share_capital",
    "reserves surplus": "retained_earnings",
    "profit loss a c": "retained_earnings",
    "loans liability": "debt",
    "secured loans": "debt",
    "unsecured loans": "debt",
    "bank od a c": "debt",
    "sundry creditors": "payables",
    "duties taxes": "other_liabilities",
    "provisions": "other_liabilities",
    "current liabilities": "other_liabilities",
    "fixed assets": "net_fixed_assets",
    "closing stock": "inventory",
    "stock in hand": "inventory",
    "sundry debtors": "receivables",
    "cash in hand": "cash",
    "bank accounts": "cash",
    "loans advances asset": "other_assets",
    "deposits asset": "other_assets",
    "investments": "other_assets",
    "current assets": "other_assets",
}

MIN_TALLY_GROUPS = 4

_ASSET_FIELDS = ("cash", "receivables", "inventory", "net_fixed_assets", "other_assets")
_LIAB_EQUITY_FIELDS = ("payables", "debt", "other_liabilities", "share_capital", "retained_earnings")


def _normalise(label: Any) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", str(label).lower()))


def _to_number(raw: Any) -> Optional[float]:
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return None if pd.isna(raw) else float(raw)
    text = str(raw).strip().replace(",", "")
    negative = text.startswith("(") and text.endswith(")")
    text = text.strip("()").replace("Dr", "").replace("Cr", "").strip()
    try:
        value = float(text)
    except ValueError:
        return None
    return -value if negative else value


def looks_like_tally(df: pd.DataFrame) -> bool:
    """True when the first column carries enough Tally primary group names."""
    if df.empty:
        return False
    labels = {_normalise(v) for v in df.iloc[:, 0].tolist()}
    return len(labels & TALLY_GROUP_FIELDS.keys()) >= MIN_TALLY_GROUPS


def _add(series: List[Optional[float]], values: List[Optional[float]]) -> List[Optional[float]]:
    return [
        (a or 0.0) + (b or 0.0) if (a is not None or b is not None) else None
        for a, b in zip(series, values)
    ]


def _sum_fields(series: Dict[str, List[Optional[float]]], fields: Tuple[str, ...], width: int) -> List[Optional[float]]:
    total: List[Optional[float]] = [None] * width
    for name in fields:
        if name in series:
            total = _add(total, series[name])
    return total


def map_tally_groups(
    df: pd.DataFrame, period_cols: List[str]
) -> Tuple[Dict[str, List[Optional[float]]], List[Dict[str, Any]]]:
    """
    Sum Tally group rows into canonical series.

    Returns (series_by_field, mapping_log). Derives ebitda when revenue, cogs
    and indirect expenses are present, and total_assets / total_liab_equity
    from their components.
    """
    width = len(period_cols)
    series: Dict[str, List[Optional[float]]] = {}
    log: List[Dict[str, Any]] = []
    label_col = df.columns[0]

    for _, row in df.iterrows():
        group = _normalise(row.get(label_col, ""))
        field = TALLY_GROUP_FIELDS.get(group)
        if field is None:
            continue
        values = [_to_number(row.get(col)) for col in period_cols]
        if all(v is None for v in values):
            continue
        values = [abs(v) if v is not None else None for v in values]
        series[field] = _add(series.get(field, [None] * width), values)
        log.append({
            "raw_label": str(row.get(label_col)).strip(),
            "canonical_field": field,
            "confidence": 1.0,
            "method": "tally_group",
        })

    if "opex" in series and "revenue" in series and "cogs" in series:
        series["ebitda"] = [
            r - c - o if None not in (r, c, o) else None
            for r, c, o in zip(series["revenue"], series["cogs"], series["opex"])
        ]
    series.pop("opex", None)

    if any(f in series for f in _ASSET_FIELDS):
        series["total_assets"] = _sum_fields(series, _ASSET_FIELDS, width)
    if any(f in series for f in _LIAB_EQUITY_FIELDS):
        series["total_liab_equity"] = _sum_fields(series, _LIAB_EQUITY_FIELDS, width)
    return series, log
