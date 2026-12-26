"""Small helpers shared by the workbook sheets."""
from __future__ import annotations

from typing import Any, Mapping, Optional, Sequence

from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter as col
from openpyxl.worksheet.worksheet import Worksheet

from src.exporters.styles import ExcelStyles as S
from src.exporters.workbook_spec import ASSUMPTIONS, FIRST_COLUMN, SINGLE, YEARLY, WorkbookSpec
from src.ingestion.units import unit_label


def safe_text(value: Any) -> str:
    """Text that Excel can never read as a formula (CWE-1236)."""
    text = str(value)
    return f"'{text}" if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def put(ws: Worksheet, row: int, column: int, value: Any, fmt: str = S.currency_format, *, bold: bool = False) -> None:
    """Write a figure: blue if typed in, green if it links to another sheet, black otherwise."""
    formula = isinstance(value, str) and value.startswith("=")
    colour = S.BLUE if not formula else (S.GREEN if "!" in value else S.BLACK)
    cell = ws.cell(row, column, value)
    cell.font, cell.number_format = Font(color=colour, bold=bold), fmt


def put_reported(ws: Worksheet, row: int, column: int, value: Optional[float], start: Optional[float] = None) -> None:
    """Write a reported figure, or leave the cell blank where the accounts do not give it.

    `start` is what the forecast starts from: the latest year shows it even if only an earlier year reported it."""
    if start is not None and value != start:
        value = start
        ws.cell(row, column).comment = Comment("Not reported for this year. As in the valuation, the last reported "
                                               "figure is used, or nil if there is none.", "Parvouch")
    if value is not None:
        put(ws, row, column, float(value))


def given(ws: Worksheet, column: int, *rows: int) -> bool:
    """Whether all these figures are there for a year, so that a formula can use them."""
    return all(ws.cell(row, column).value is not None for row in rows)


def amounts_in(metadata: Mapping[str, Any]) -> str:
    """Currency and unit of the amounts, such as "INR Crores". Some units already name their currency."""
    currency, unit = str(metadata.get("currency") or ""), unit_label(metadata.get("unit"))
    return unit if currency and currency in unit else f"{currency} {unit}".strip()


def yearly(name: str, column: str) -> str:
    """Reference to the active figure for a year, e.g. '02_Assumptions'!F5."""
    return f"'{ASSUMPTIONS}'!{column}{YEARLY[name][0]}"


def single(name: str) -> str:
    return f"'{ASSUMPTIONS}'!$E${SINGLE[name][0]}"


def statement_sheet(wb, title: str, heading: str, spec: WorkbookSpec, labels: Mapping[int, str],
                    bold_rows: Sequence[int] = ()) -> Worksheet:
    ws = wb.create_sheet(title)
    ws["A1"].value, ws["A1"].font = heading, Font(bold=True, size=14)
    ws.cell(3, 1, "Line Item").font = Font(bold=True)
    for i, period in enumerate(spec.periods):
        cell = ws.cell(3, FIRST_COLUMN + i, safe_text(period))
        cell.font, cell.alignment = Font(bold=True), Alignment(horizontal="center")
        ws.column_dimensions[col(FIRST_COLUMN + i)].width = spec.amount_width
    for row, label in labels.items():
        ws.cell(row, 1, label).font = Font(bold=row in bold_rows)
    ws.column_dimensions["A"].width = 38
    return ws
