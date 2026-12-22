"""Small helpers shared by the workbook sheets."""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter as col
from openpyxl.worksheet.worksheet import Worksheet

from src.exporters.styles import ExcelStyles as S
from src.exporters.workbook_spec import ASSUMPTIONS, FIRST_COLUMN, SINGLE, YEARLY, WorkbookSpec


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
        ws.column_dimensions[col(FIRST_COLUMN + i)].width = 15
    for row, label in labels.items():
        ws.cell(row, 1, label).font = Font(bold=row in bold_rows)
    ws.column_dimensions["A"].width = 38
    return ws
