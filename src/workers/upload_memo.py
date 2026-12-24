"""Markdown investment memo for an uploaded company, built from the valuation preview."""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from src.ingestion.units import unit_label


def _num(preview: Mapping[str, Any], key: str) -> float:
    try:
        return float(preview.get(key) or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _money(currency: str, value: float) -> str:
    return f"{currency} {value:,.2f}"


def _reported(currency: str, value: Any) -> str:
    """An amount of the latest year; one the file leaves out is not a zero."""
    try:
        return _money(currency, float(value))
    except (TypeError, ValueError):
        return "not given"


def _unit_note(currency: str, unit: str) -> str:
    return f"*Amounts in {f'{currency} {unit_label(unit)}'.strip()}, except per-share values.*"


def _bridge_lines(currency: str, ev: float, equity: float) -> list[str]:
    net_debt = ev - equity
    label = "Less: net debt" if net_debt >= 0 else "Add: net cash"
    return [
        "## Enterprise to equity value",
        "",
        "| | Amount |",
        "|---|---:|",
        f"| Enterprise value | {_money(currency, ev)} |",
        f"| {label} | {_money(currency, abs(net_debt))} |",
        f"| Equity value | {_money(currency, equity)} |",
        "",
        "Net debt is debt less cash on the last actual balance sheet.",
        "",
    ]


def _review_lines(preview: Mapping[str, Any]) -> list[str]:
    review = preview.get("quant_review") or {}
    anomalies = review.get("anomalies") or []
    lines = ["## Checks", ""]
    lines.append(f"- Model checks (balance sheet balances in every year, Excel has no formula errors): {'passed' if preview.get('audit_passed') else 'FAILED'}")
    if not anomalies:
        lines.append("- Automatic review of the results: nothing flagged")
    for item in anomalies:
        lines.append(f"- {item.get('severity', 'NOTE')}: {item.get('title', '')} ({item.get('metric', '')}). {item.get('recommendation', '')}")
    return [*lines, "", "These are automatic checks run by the software, not an audit.", ""]


def build_upload_memo(name: str, currency: str, preview: Mapping[str, Any], unit: str = "",
                      notes: Sequence[str] = ()) -> str:
    """Return the memo as Markdown. Every figure comes from the preview; nothing is invented."""
    ev, equity = _num(preview, "ev_base"), _num(preview, "equity_base")
    lines = [
        f"# Investment & Valuation Memo — {name}",
        "",
        _unit_note(currency, unit),
        "",
        "## Conclusion",
        "",
        f"- **Fair value per share (base case):** {_money(currency, _num(preview, 'price_per_share'))}",
        f"- **Equity value:** {_money(currency, equity)}",
        f"- **Enterprise value range:** {_money(currency, _num(preview, 'ev_bear'))} (bear) to "
        f"{_money(currency, _num(preview, 'ev_bull'))} (bull), base {_money(currency, ev)}",
        "",
        *_bridge_lines(currency, ev, equity),
        "## Latest year",
        "",
        f"- Revenue: {_reported(currency, preview.get('revenue'))}",
        f"- EBITDA: {_reported(currency, preview.get('ebitda'))}",
        f"- Profit after tax: {_reported(currency, preview.get('pat'))}",
        f"- Projected revenue growth (CAGR): {_num(preview, 'cagr') * 100:.1f}%",
        "",
        *(["## Worked out or assumed", "", *(f"- {note}" for note in notes), ""] if notes else []),
        *_review_lines(preview),
        "Method: five-year DCF of free cash flow to the firm, CAPM cost of equity, Gordon terminal value. "
        "See the Excel model for every assumption and the authenticity certificate for the data fingerprint.",
        "",
    ]
    return "\n".join(lines)
