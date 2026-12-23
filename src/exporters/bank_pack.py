"""PDF and PowerPoint pages for a bank valuation, printed from the shared BankReport rows."""
from __future__ import annotations

from typing import Any, List, Sequence
from xml.sax.saxutils import escape

from pptx import Presentation
from pptx.util import Inches, Pt
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from financial_engine.reporting.bank_report import FADE, LIMITS, METHOD, RATES_TITLE, BankReport, Row
from src.exporters.audit_annexure import verify_address

PAGE_WIDTH = 540
TABLE_TEXT = Pt(12)
_INK, _MUTED, _RULE = colors.HexColor("#0F172A"), colors.HexColor("#64748B"), colors.HexColor("#CBD5E1")


def _style(name: str, size: float, *, bold: bool = False, right: bool = False, color: Any = _INK) -> ParagraphStyle:
    return ParagraphStyle(name, fontName="Helvetica-Bold" if bold else "Helvetica", fontSize=size,
                          leading=size * 1.3, alignment=2 if right else 0, textColor=color)


TITLE, SECTION = _style("BankTitle", 15, bold=True), _style("BankSection", 10, bold=True)
BODY, NOTE = _style("BankBody", 8.5), _style("BankNote", 8, color=_MUTED)
CELL, CELL_BOLD = _style("BankCell", 8), _style("BankCellBold", 8, bold=True)
NUMBER, HEAD = _style("BankNumber", 8, right=True), _style("BankHead", 8, bold=True, right=True)


def _table(header: Sequence[str], rows: Sequence[Row], label_width: float) -> Table:
    width = (PAGE_WIDTH - label_width) / (len(header) - 1)
    data = [[Paragraph(escape(text), HEAD if i else CELL_BOLD) for i, text in enumerate(header)]]
    data += [[Paragraph(escape(text), NUMBER if i else CELL) for i, text in enumerate(row)] for row in rows]
    table = Table(data, colWidths=[label_width] + [width] * (len(header) - 1), repeatRows=1)
    table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LINEBELOW", (0, 0), (-1, 0), 1, _INK),
        ("LINEBELOW", (0, 1), (-1, -1), 0.4, _RULE),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))
    return table


def _section(title: str, *content: Any) -> KeepTogether:
    return KeepTogether([Paragraph(escape(title), SECTION), Spacer(1, 3), *content, Spacer(1, 10)])


def _points(report: BankReport) -> List[str]:
    found = [f"{a['title']} ({a['metric']}). {a['recommendation']}" for a in report.review["anomalies"]]
    return found or [report.review["summary"]]


def build_bank_pdf(compiler: Any, path: str, report: BankReport, meta: dict, audit_passed: bool) -> None:
    certificate = str(meta.get("merkle_root_sha256") or "")
    certificate_label = f"{certificate[:24]}..." if certificate else "not issued"
    checks = (f"Balance check {float(meta.get('max_discrepancy') or 0.0):.2f}. "
              f"{'All model checks passed.' if audit_passed else 'Model checks need review.'}")
    bullets = [Paragraph(f"&bull; {escape(text)}", BODY) for text in _points(report)]
    limits = [Paragraph(f"&bull; {escape(text)}", BODY) for text in LIMITS]
    rates = [Paragraph(f"&bull; {escape(text)}", BODY) for text in report.rate_notes]
    source = str(meta.get("source_label") or report.source)
    story: List[Any] = [
        Paragraph(escape(f"{report.name} ({report.ticker})"), TITLE),
        Paragraph(escape(f"Bank valuation, {meta['valuation_date']}. {meta['display_standard']}. "
                         f"Amounts in {report.unit}."), NOTE),
        Paragraph(escape(f"Source: {source}"), NOTE),
        Paragraph(escape(checks), NOTE),
        Spacer(1, 10),
        _section("Result", _table(["Measure", "Result"], report.headline, 300)),
        _section("Range of value", _table(["Case", "Per share"], report.range_rows, 380), Spacer(1, 3),
                 Paragraph(escape(FADE), BODY)),
        _section("Points to weigh", *bullets),
        _section("Reported accounts", _table(report.history_header, report.history, 190)),
        _section("Forecast", _table(report.forecast_header, report.forecast_rows, 190), Spacer(1, 3),
                 Paragraph(escape(METHOD), BODY)),
        *([_section(RATES_TITLE, *rates)] if rates else []),
        _section("From payouts to value per share", _table(["Step", report.unit], report.bridge, 380)),
        _section(f"Sensitivity: value per share ({report.currency})",
                 _table(report.sensitivity_header, report.sensitivity, 140)),
        _section("Simulation", _table(["Measure", "Result"], report.simulation, 300)),
        _section("Limits of this valuation", *limits),
    ]

    def footer(canvas: Any, doc: Any) -> None:
        canvas.saveState()
        canvas.setFont("Helvetica", 6.5)
        canvas.setFillColor(_MUTED)
        canvas.drawString(36, 14, f"Audit certificate ID: {certificate_label} | Verify a copy: {verify_address()}")
        canvas.drawRightString(letter[0] - 36, 14, f"Page {doc.page}")
        canvas.restoreState()

    compiler._append_audit_annexure(story, meta, str(meta["valuation_date"]), TITLE, NOTE, CELL, CELL_BOLD)
    SimpleDocTemplate(path, pagesize=letter, leftMargin=36, rightMargin=36, topMargin=30, bottomMargin=30,
                      title=f"{report.name} valuation").build(story, onFirstPage=footer, onLaterPages=footer)


def _slide(compiler: Any, prs: Any, title: str, subtitle: str = "") -> Any:
    slide = compiler._add_slide(prs)
    compiler._add_slide_header(slide, title, subtitle=subtitle or None)
    return slide


def _text(slide: Any, compiler_color: Any, top: float, height: float, lines: Sequence[str], size: float = 13) -> None:
    box = slide.shapes.add_textbox(Inches(0.8), Inches(top), Inches(11.7), Inches(height))
    box.text_frame.word_wrap = True
    for i, line in enumerate(lines):
        paragraph = box.text_frame.paragraphs[0] if i == 0 else box.text_frame.add_paragraph()
        paragraph.text = line
        paragraph.font.size, paragraph.font.color.rgb = Pt(size), compiler_color
        paragraph.space_after = Pt(8)


def build_bank_pptx(compiler: Any, path: str, report: BankReport, meta: dict, audit_passed: bool,
                    text_color: Any) -> None:
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    amounts = f"Amounts in {report.unit}"

    slide = _slide(compiler, prs, f"{report.name} ({report.ticker})",
                   f"Bank valuation, {meta['valuation_date']}. {meta['display_standard']}.")
    values = report.values
    cards = (
        ("Value per share", f"{report.currency} {report.value:,.2f}", f"{report.gap:+.1%} versus market"),
        ("Range per share", f"{values.low:,.2f} to {values.high:,.2f}", report.currency),
        ("Market price", f"{report.currency} {report.price:,.2f}", "Current quote"),
    )
    for i, (label, value, note) in enumerate(cards):
        compiler._add_kpi_card(slide, 0.8 + i * 3.95, 2.2, 3.75, 1.6, label, value, note)
    source = str(meta.get("source_label") or report.source)
    _text(slide, text_color, 4.3, 1.8, [f"Source: {source}"], 12)

    slide = _slide(compiler, prs, "Result and range")
    compiler._add_pptx_table(slide, 0.8, 1.8, 5.7, 3.6, ["Measure", "Result"], report.headline, [3.2, 2.5])
    compiler._add_pptx_table(slide, 6.9, 1.8, 5.6, 1.8, ["Case", "Per share"], report.range_rows, [3.9, 1.7])
    slide = _slide(compiler, prs, "How the value is reached, and points to weigh")
    _text(slide, text_color, 1.8, 5.2, [METHOD, FADE, *_points(report), *LIMITS], 14)
    if report.rate_notes:
        slide = _slide(compiler, prs, RATES_TITLE)
        _text(slide, text_color, 1.8, 5.2, report.rate_notes, 14)

    n = len(report.history_header) - 1
    slide = _slide(compiler, prs, "Reported accounts", amounts)
    compiler._add_pptx_table(slide, 0.8, 1.9, 11.7, 4.0, report.history_header, report.history, [4.2] + [7.5 / n] * n)
    slide = _slide(compiler, prs, "Forecast", amounts)
    compiler._add_pptx_table(slide, 0.8, 1.9, 11.7, 3.8, report.forecast_header, report.forecast_rows, [4.2] + [1.5] * 5)
    slide = _slide(compiler, prs, "Value and sensitivity", f"Value per share in {report.currency}")
    compiler._add_pptx_table(slide, 0.8, 1.9, 5.2, 2.6, ["Step", report.unit], report.bridge, [3.5, 1.7])
    compiler._add_pptx_table(slide, 6.3, 1.9, 6.2, 2.8, report.sensitivity_header, report.sensitivity, [1.7] + [0.9] * 5)
    compiler._add_pptx_table(slide, 0.8, 4.9, 5.2, 1.9, ["Simulation", "Result"], report.simulation, [3.5, 1.7])
    for shape in (shape for page in prs.slides for shape in page.shapes if shape.has_table):
        for cell in shape.table.iter_cells():
            cell.text_frame.paragraphs[0].font.size = TABLE_TEXT
            cell.text_frame.paragraphs[0].font.color.rgb = text_color
    compiler._slide_8_audit_certificate(prs, meta, audit_passed, quant_review=report.review)
    prs.save(path)
