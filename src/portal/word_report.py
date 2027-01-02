"""Editable Word (.docx) valuation report built from a finished valuation job.

The report is a draft for the valuer to review, complete and sign. It only states
figures the engine produced; anything the engine cannot know (client, purpose,
valuation date, applicable standard) is left as a bracketed field to fill in.
"""
from __future__ import annotations

import io
from datetime import datetime, timezone
from typing import Any, Mapping

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt, RGBColor

from financial_engine.reporting.bank_report import FADE as BANK_FADE, METHOD as BANK_METHOD
from .report_purposes import GENERAL, PrescribedValue, ReportPurpose, Signatory
from financial_engine.core.accounting import difference_text
from src.exporters.audit_annexure import SCOPE_NOTE as ANNEXURE_SCOPE_NOTE, TITLE as ANNEXURE_TITLE, annexure_rows
from src.exporters.model_checks import NOT_AN_AUDIT
from src.ingestion.units import unit_label

BRAND_GREEN = RGBColor(0x05, 0x96, 0x69)
MUTED = RGBColor(0x46, 0x57, 0x4F)
FILL_IN = RGBColor(0xB4, 0x53, 0x09)
DOCX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

LIMITING_CONDITIONS = (
    "Financial information was taken from the uploaded books or public filings named in the authenticity "
    "certificate and was not audited by the preparer of this report.",
    "Projections are estimates of future performance; actual results will differ and the differences may be material.",
    "The value is stated as at the valuation date and for the stated purpose only, and should not be used for any other purpose.",
    "This draft was generated with Parvouch. The professional who signs the report is responsible for reviewing the "
    "assumptions, applying professional judgement and issuing the final report.",
)


NOTES_TITLE = "Sources and assumptions"
RATES_SOURCED = (
    f"\"{NOTES_TITLE}\" says where the risk-free rate, equity risk premium and long-run growth come from, and dates each "
    "published figure. A rate it does not mention was set by the valuer. Published figures may be older than the "
    "valuation date, so check them before signing."
)
# Results saved before sources were recorded have no such section to point to.
RATES_NOT_SOURCED = (
    "This report does not record where the risk-free rate, equity risk premium, long-run growth and exit multiple come "
    "from. Treat them as assumptions and check them before signing."
)


def _num(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _money(value: Any, currency: str, suffix: str = "") -> str:
    amount = _num(value)
    if amount is None:
        return "Not available"
    return f"{currency} {amount:,.2f}{suffix}"


def _pct(value: Any) -> str:
    amount = _num(value)
    return "Not available" if amount is None else f"{amount:.2f}%"


def _fill_in(paragraph, text: str) -> None:
    run = paragraph.add_run(f"[{text}]")
    run.font.color.rgb = FILL_IN
    run.italic = True


def _labelled_line(doc: Document, label: str, value: str | None = None, fill_hint: str | None = None) -> None:
    paragraph = doc.add_paragraph()
    paragraph.add_run(f"{label}: ").bold = True
    if value is not None:
        paragraph.add_run(value)
    else:
        _fill_in(paragraph, fill_hint or "to be completed by the valuer")


def _table(doc: Document, rows: list[tuple[str, str]], header: tuple[str, str] | None = None) -> None:
    table = doc.add_table(rows=0, cols=2)
    table.style = "Light Grid Accent 1"
    if header:
        cells = table.add_row().cells
        for cell, text in zip(cells, header):
            cell.text = text
            cell.paragraphs[0].runs[0].bold = True
    for label, value in rows:
        cells = table.add_row().cells
        cells[0].text = label
        cells[1].text = value
    doc.add_paragraph()


def _heading(doc: Document, text: str) -> None:
    number = getattr(doc, "_section_number", 0) + 1
    doc._section_number = number
    heading = doc.add_heading(f"{number}. {text}", level=1)
    for run in heading.runs:
        run.font.color.rgb = BRAND_GREEN


def _cover(doc: Document, company: Mapping[str, Any], generated: str, purpose: ReportPurpose) -> None:
    title = doc.add_heading(purpose.title, level=0)
    title.alignment = WD_ALIGN_PARAGRAPH.LEFT
    subject = doc.add_paragraph()
    run = subject.add_run(str(company.get("name") or "Subject company"))
    run.bold = True
    run.font.size = Pt(18)
    note = doc.add_paragraph()
    note_run = note.add_run(
        f"Draft prepared with Parvouch on {generated}. For review, completion and signature by "
        f"{purpose.signatory.signed_by}."
    )
    note_run.font.color.rgb = MUTED
    note_run.italic = True


def _engagement(doc: Document, purpose: ReportPurpose) -> None:
    _heading(doc, "Engagement")
    _labelled_line(doc, "Client", fill_hint="client name and address")
    if purpose.purpose_line:
        _labelled_line(doc, "Purpose of valuation", purpose.purpose_line)
    else:
        _labelled_line(doc, "Purpose of valuation", fill_hint="e.g. fundraise, ESOP, internal decision")
    _labelled_line(doc, "Valuation date", fill_hint="date")
    _labelled_line(doc, "Standard applied", fill_hint=purpose.standard_hint)
    _labelled_line(doc, "Premise of value", fill_hint="e.g. going concern, fair market value")


def _subject(doc: Document, company: Mapping[str, Any]) -> None:
    _heading(doc, "Subject company")
    _table(doc, [
        ("Name", str(company.get("name") or "Not available")),
        ("Identifier / ticker", str(company.get("ticker") or "Not available")),
        ("Exchange / status", str(company.get("exchange") or ("Listed" if company.get("is_public", True) else "Unlisted"))),
        ("Industry", str(company.get("industry") or "Not available")),
        ("Reporting currency", str(company.get("currency") or "Not available")),
    ])


def _methodology(
    doc: Document, company: Mapping[str, Any], bank: Mapping[str, Any] | None = None, prescribed: PrescribedValue | None = None,
) -> None:
    _heading(doc, "Approach and method")
    if prescribed:
        _labelled_line(doc, "Method set by the rule", prescribed.method)
    if bank:
        doc.add_paragraph(f"Income approach: {BANK_METHOD[0].lower()}{BANK_METHOD[1:]}")
        doc.add_paragraph(f"{BANK_FADE} The cost of equity is estimated at {_pct(bank.get('cost_of_equity_pct'))}.")
    else:
        _cash_flow_method(doc, company)
    # A rule that sets the method leaves no approach to choose or weight.
    if not prescribed:
        _reasons(doc)


def _cash_flow_method(doc: Document, company: Mapping[str, Any]) -> None:
    doc.add_paragraph(
        "Income approach: discounted cash flow (DCF). Free cash flows were projected from a linked, "
        "balanced three-statement model and discounted at the weighted average cost of capital (WACC), "
        f"estimated at {_pct(company.get('wacc'))} in the company's reporting currency. A terminal value "
        "captures cash flows beyond the explicit forecast period, when sales, fixed assets and working capital "
        "all grow at the long-run rate."
    )
    doc.add_paragraph(
        "Market approach: comparable listed companies were used as a cross-check where peer data was available."
    )


def _reasons(doc: Document) -> None:
    paragraph = doc.add_paragraph()
    paragraph.add_run("Valuer's reasons for the approach chosen and weights applied: ").bold = True
    _fill_in(paragraph, "to be completed by the valuer")


def aggregate_unit(company: Mapping[str, Any]) -> str:
    """Unit for enterprise and equity value, matching the app: crore for INR, billion otherwise."""
    explicit = company.get("unit")
    if explicit:
        return unit_label(str(explicit))
    return "Cr" if str(company.get("currency") or "").upper() == "INR" else "B"


def _prescribed_value(doc: Document, prescribed: PrescribedValue | None) -> None:
    """The value the rule itself defines, left for the valuer to complete."""
    if not prescribed:
        return
    _heading(doc, prescribed.heading)
    doc.add_paragraph(prescribed.intro)
    for term, meaning in prescribed.terms:
        paragraph = doc.add_paragraph()
        paragraph.add_run(f"{term}: ").bold = True
        paragraph.add_run(f"{meaning} ")
        _fill_in(paragraph, "amount")
    label, hint = prescribed.result
    _labelled_line(doc, label, fill_hint=hint)


def _conclusion(
    doc: Document, company: Mapping[str, Any], bank: Mapping[str, Any] | None = None, purpose: ReportPurpose = GENERAL,
) -> None:
    currency = str(company.get("currency") or "")
    unit_suffix = f" {aggregate_unit(company)}".rstrip()
    _heading(doc, "Income approach value (comparison only)" if purpose.prescribed else "Summary of value")
    if purpose.value_note:
        doc.add_paragraph().add_run(purpose.value_note).bold = True
    rows = [
        ("Enterprise value", _money(company.get("enterprise_value"), currency, unit_suffix)),
        ("Equity value", _money(company.get("equity_value"), currency, unit_suffix)),
        ("Discount rate (WACC)", _pct(company.get("wacc"))),
    ]
    if bank:
        rows = [
            rows[1],
            ("Cost of equity", _pct(company.get("wacc"))),
            ("Price to book at this value", f"{_num(bank.get('implied_pb')) or 0.0:.2f}x"),
            ("Range per share", f"{_money(bank.get('low_value_per_share'), currency)} to "
                                f"{_money(bank.get('high_value_per_share'), currency)}"),
        ]
    per_share = _num(company.get("fair_value_per_share"))
    market = _num(company.get("current_market_price"))
    if per_share:
        rows.append(("Income approach value per share" if purpose.prescribed else "Value per share", _money(per_share, currency)))
    if market and per_share:
        gap = (per_share / market - 1.0) * 100.0
        direction = "above" if gap >= 0 else "below"
        rows.append(("Market price on run date", _money(market, currency)))
        rows.append(("Value versus market price", f"{abs(gap):.2f}% {direction} market"))
    _table(doc, rows, header=("Measure", "Result"))


def _market_check(doc: Document, check: Mapping[str, Any] | None, currency: str) -> None:
    """Reverse-DCF cross-check: what the share price implies versus the model."""
    if not check:
        return
    _heading(doc, "Market cross-check")
    rows: list[tuple[str, str]] = [
        ("Discount rate implied by the price", _pct(check.get("implied_wacc_pct"))),
        ("Discount rate used in the model", _pct(check.get("model_wacc_pct"))),
        ("Growth forever implied by the price", _pct(check.get("implied_terminal_growth_pct"))),
        ("Growth forever used in the model", _pct(check.get("model_terminal_growth_pct"))),
    ]
    if check.get("exit_multiple_value") is not None:
        multiple = _num(check.get("exit_multiple"))
        label = f"Value at {multiple:.0f}x EBITDA exit" if multiple else "Value at exit multiple"
        rows.append((label, _money(check.get("exit_multiple_value"), currency)))
    _table(doc, rows, header=("Measure", "Result"))
    doc.add_paragraph(str(check.get("verdict") or ""))


def _valuer_judgements(doc: Document, log: list[Mapping[str, Any]] | None) -> None:
    """Assumptions the valuer changed from the calibrated values, with reasons."""
    if not log:
        return
    _heading(doc, "Valuer's judgements")
    doc.add_paragraph(
        "The following assumptions were changed from the values calibrated from the company's own history. "
        "The certificate ID covers each change and its reason, so altering one would change the ID."
    )
    table = doc.add_table(rows=1, cols=4)
    table.style = "Light Grid Accent 1"
    for cell, text in zip(table.rows[0].cells, ("Assumption", "Calibrated", "Used", "Reason")):
        cell.text = text
        cell.paragraphs[0].runs[0].bold = True
    for entry in log:
        cells = table.add_row().cells
        cells[0].text = str(entry.get("label") or entry.get("field") or "")
        cells[1].text = _pct(entry.get("calibrated_pct"))
        cells[2].text = _pct(entry.get("override_pct"))
        cells[3].text = str(entry.get("reason") or "")
    doc.add_paragraph()


def _model_notes(doc: Document, notes: list[str] | None) -> None:
    """Lines the accounts did not report: how each was worked out, or what was assumed."""
    if not notes:
        return
    _heading(doc, NOTES_TITLE)
    for note in notes:
        doc.add_paragraph(str(note), style="List Bullet")


def _range(doc: Document, monte_carlo: Mapping[str, Any] | None, currency: str, purpose: ReportPurpose = GENERAL) -> None:
    if not monte_carlo:
        return
    percentiles = [("10th percentile", "pct_10"), ("25th percentile", "pct_25"), ("75th percentile", "pct_75"), ("90th percentile", "pct_90")]
    rows = [(label, _money(monte_carlo.get(key), currency)) for label, key in percentiles if monte_carlo.get(key) is not None]
    if not rows:
        return
    _heading(doc, "Range of income approach value (comparison only)" if purpose.prescribed else "Range of value")
    doc.add_paragraph(
        "Per-share value across 10,000 simulated combinations of growth, margin and discount-rate assumptions:"
    )
    _table(doc, rows, header=("Percentile", "Value per share"))


def _checks(doc: Document, audit: Mapping[str, Any] | None, merkle_root: str | None) -> None:
    _heading(doc, "Model checks and sources")
    doc.add_paragraph(NOT_AN_AUDIT)
    audit = audit or {}
    status = "Passed" if audit.get("is_valid") else "Need review" if audit else "Not available"
    largest = _num(audit.get("max_discrepancy"))
    rows = [("Accounting checks", status), ("Largest difference", "Not checked" if largest is None else difference_text(largest))]
    for check in audit.get("checks") or []:
        result = {True: "Passed", False: "Failed"}.get(check.get("passed"), "Not run")
        rows.append((str(check.get("name", "Check")), result))
    _table(doc, rows, header=("Check", "Result"))
    if merkle_root:
        doc.add_paragraph(
            "The accompanying Excel model keeps the source figures and the formulas behind the results. "
            "The authenticity certificate is attached as the last annexure to this report."
        )


def _annexure(doc: Document, result: Mapping[str, Any], generated: str) -> None:
    """Last page: the authenticity certificate, built from what the job recorded."""
    meta = {
        **(result.get("audit_annexure") or {}),
        "name": (result.get("company") or {}).get("name"),
        "merkle_root_sha256": result.get("merkle_root_sha256"),
        "is_bank": bool(result.get("bank_valuation")),
        # Word reports are only built by the hosted service, which records them on download.
        "registered_online": True,
    }
    rows = annexure_rows(meta, generated)
    if rows is None:
        return
    doc.add_page_break()
    doc.add_heading(ANNEXURE_TITLE, level=1)
    doc.add_paragraph(ANNEXURE_SCOPE_NOTE).runs[0].italic = True
    _table(doc, rows, header=("Item", "Record"))


def _conditions_and_signature(doc: Document, notes: list[str] | None, signatory: Signatory) -> None:
    _heading(doc, "Assumptions and limiting conditions")
    for condition in (*LIMITING_CONDITIONS, RATES_SOURCED if notes else RATES_NOT_SOURCED):
        doc.add_paragraph(condition, style="List Number")
    _heading(doc, "Valuer's declaration and signature")
    _fill_in(doc.add_paragraph(), "valuer's statement of independence and conclusion of value")
    for label, hint in ((signatory.name_label, ""), *signatory.details, ("Place", ""), ("Date", ""), ("Signature", "")):
        _labelled_line(doc, label, fill_hint=hint)


def _regulatory(doc: Document, purpose: ReportPurpose) -> None:
    _heading(doc, "Regulatory points and valuer's checklist")
    if purpose.regulatory_points:
        doc.add_paragraph(
            "Points the valuer should confirm against the current text of the rules before signing. "
            "This is a working checklist, not legal advice."
        ).runs[0].italic = True
        for point in purpose.regulatory_points:
            doc.add_paragraph(point, style="List Bullet")
    for item in purpose.checklist:
        doc.add_paragraph(f"☐ {item}")


def build_word_report(
    result: Mapping[str, Any],
    generated_at: datetime | None = None,
    purpose: ReportPurpose | None = None,
) -> bytes:
    """Return the .docx bytes for a finished valuation result."""
    purpose = purpose or GENERAL
    company = result.get("company") or {}
    generated = (generated_at or datetime.now(timezone.utc)).strftime("%d %B %Y")
    doc = Document()
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(11)

    _cover(doc, company, generated, purpose)
    _engagement(doc, purpose)
    _subject(doc, company)
    bank = result.get("bank_valuation")
    _methodology(doc, company, bank, purpose.prescribed)
    _regulatory(doc, purpose)
    _prescribed_value(doc, purpose.prescribed)
    _conclusion(doc, company, bank, purpose)
    _valuer_judgements(doc, result.get("assumption_log"))
    _model_notes(doc, result.get("model_notes"))
    _market_check(doc, result.get("market_check"), str(company.get("currency") or ""))
    _range(doc, result.get("monte_carlo"), str(company.get("currency") or ""), purpose)
    _checks(doc, result.get("accounting_audit"), result.get("merkle_root_sha256"))
    _conditions_and_signature(doc, result.get("model_notes"), purpose.signatory)
    _annexure(doc, result, generated)

    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def report_filename(result: Mapping[str, Any], purpose: ReportPurpose | None = None) -> str:
    company = result.get("company") or {}
    stem = "".join(ch for ch in str(company.get("ticker") or company.get("name") or "company") if ch.isalnum() or ch in "-_")
    tag = "" if purpose is None or purpose.key == "general" else f"_{purpose.key.upper()}"
    return f"{stem or 'company'}{tag}_Valuation_Report_DRAFT.docx"
