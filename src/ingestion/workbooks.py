"""
workbooks.py - Reads the tables on the sheets of an Excel workbook.
"""
from __future__ import annotations

from pathlib import Path
from typing import List, Optional, Sequence

import pandas as pd

from src.ingestion.columns import column_names, is_text
from src.ingestion.headings import names_its_column
from src.ingestion.normalizer import names_a_line
from src.ingestion.tables import Part, parts_of, with_titles

_LINES_TRIED = 500  # a longer sheet is read to its end only when these name a year or a line of accounts


def _rows(book: pd.ExcelFile, sheet: str) -> List[List[str]]:
    def first(lines: Optional[int]) -> List[List[str]]:
        cells = pd.read_excel(book, sheet_name=sheet, header=None, dtype=str, nrows=lines).fillna("")
        return [[str(cell).strip() for cell in row] for row in cells.to_numpy()]

    rows = first(_LINES_TRIED)
    may_hold_accounts = len(rows) == _LINES_TRIED and any(names_its_column(cell) or names_a_line(cell) for row in rows for cell in row if is_text(cell))
    return first(None) if may_hold_accounts else rows


def _table(part: Part, first: Part, rows: Sequence[Sequence[str]], sheet: str) -> pd.DataFrame:
    headings = part.headings or [""] * max(map(len, rows), default=0)
    lines = [rows[place] for place in part.lines]
    return with_titles(pd.DataFrame(lines, columns=column_names(headings)), part, first, rows, sheet)


def read_workbook(path: Path) -> List[pd.DataFrame]:
    """The tables on every sheet, each from its headings on and with its sheet and its titles in its `attrs`."""
    with pd.ExcelFile(path) as book:
        sheets = {str(sheet): _rows(book, sheet) for sheet in book.sheet_names}
    return [_table(part, parts[0], rows, sheet) for sheet, rows in sheets.items() if (parts := parts_of(rows)) for part in parts]
