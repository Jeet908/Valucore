"""
workbooks.py - Reads the tables on the sheets of an Excel workbook.
"""
from __future__ import annotations

from pathlib import Path
from typing import List, Optional

import pandas as pd

from src.ingestion.columns import is_text
from src.ingestion.headings import names_its_column
from src.ingestion.normalizer import names_a_line
from src.ingestion.tables import tables_in

_LINES_TRIED = 500  # a longer sheet is read to its end only when these name a year or a line of accounts


def _rows(book: pd.ExcelFile, sheet: str) -> List[List[str]]:
    def first(lines: Optional[int]) -> List[List[str]]:
        cells = pd.read_excel(book, sheet_name=sheet, header=None, dtype=str, nrows=lines).fillna("")
        return [[str(cell).strip() for cell in row] for row in cells.to_numpy()]

    rows = first(_LINES_TRIED)
    may_hold_accounts = len(rows) == _LINES_TRIED and any(names_its_column(cell) or names_a_line(cell) for row in rows for cell in row if is_text(cell))
    return first(None) if may_hold_accounts else rows


def read_workbook(path: Path) -> List[pd.DataFrame]:
    """The tables on every sheet, each from its headings on and with its sheet and its titles in its `attrs`."""
    with pd.ExcelFile(path) as book:
        sheets = {str(sheet): _rows(book, sheet) for sheet in book.sheet_names}
    return [table for sheet, rows in sheets.items() for table in tables_in(rows, sheet)]
