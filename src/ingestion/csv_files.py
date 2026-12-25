"""
csv_files.py - Reads the tables in a CSV file, whatever its encoding and separator and whatever stands above them.

Files put together by hand often have a comma too many, at the end of a line or in a name or a date without quotation marks.
Such a line is put right where that is certain. Otherwise the file is refused: a line is never left out without saying so.
"""
from __future__ import annotations

import codecs
import csv
import io
from collections import Counter
from itertools import islice
from pathlib import Path
from typing import Collection, Iterable, Iterator, List, NamedTuple, Optional, Sequence

import pandas as pd

from financial_engine.core.fiscal_years import continues_a_date
from src.ingestion.columns import column_names, holds_amounts, is_amount, is_text
from src.ingestion.headings import LINES_READ, amount_columns, names_its_column, text_of
from src.ingestion.tables import Part, parts_of, with_titles

csv.field_size_limit(2**31 - 1)  # a very long remark is no reason to stop

# The comma comes last, as amounts and names may hold one too.
_SEPARATORS = {";": "a semicolon", "\t": "a tab", "|": "a vertical bar", ",": "a comma"}


class _Row(NamedTuple):
    start: int  # the line of the file it begins on: a cell in quotation marks may run over several
    cells: List[str]


def _joined(cells: Sequence[str], places: Collection[int]) -> List[str]:
    """The cells, with those at these places joined to the one before."""
    row: List[str] = []
    for place, cell in enumerate(cells):
        if place in places:
            row[-1] = f"{row[-1]},{cell}"
        else:
            row.append(cell)
    return row


def _has_amounts(cells: Sequence[str]) -> bool:
    return bool(amount_columns([text_of(cell) for cell in cells]))


def _with_whole_dates(cells: List[str]) -> List[str]:
    """The cells, with "December 31" and " 2024" in one again. Beside amounts, 2024 may be one too if no space comes before it."""
    split = [place for place in range(1, len(cells)) if continues_a_date(cells[place - 1], cells[place])]
    whole = _joined(cells, split)
    return _joined(cells, [place for place in split if cells[place].startswith(" ")]) if split and _has_amounts(whole) else whole


def _rows(lines: Sequence[str], separator: str) -> Iterator[_Row]:
    reader, start = csv.reader(lines, delimiter=separator), 0
    for cells in reader:
        yield _Row(start, _with_whole_dates(cells) if separator == "," else cells)
        start = reader.line_num


def _separator(lines: Sequence[str]) -> str:
    """The one that splits the most lines into the same number of cells, whatever stands above the table."""
    def lines_split(separator: str) -> int:
        widths = Counter(len(row.cells) for row in islice(_rows(lines, separator), LINES_READ) if len(row.cells) > 1)
        return max(widths.values(), default=0)

    counts = {separator: lines_split(separator) for separator in _SEPARATORS}
    return max(counts, key=counts.__getitem__) if any(counts.values()) else ","


def _filled(cells: Sequence[str]) -> List[str]:
    """The cells up to the last one that is not blank."""
    return list(cells[:max((place for place, cell in enumerate(cells, 1) if cell.strip()), default=0)])


def _texts_after_a_text(cells: Sequence[str]) -> List[int]:
    texts = [is_text(text_of(cell)) for cell in cells]
    return [place for place in range(1, len(cells)) if texts[place - 1] and texts[place]]


def _after_a_space(cells: Sequence[str]) -> List[int]:
    """Where a text seems to be split at its commas: there, a comma is mostly followed by a space."""
    return [place for place in _texts_after_a_text(cells) if cells[place].startswith(" ")]


def _amount_places(headings: Sequence[str], rows: Iterable[_Row]) -> List[int]:
    """The columns for amounts: those whose headings name a year or, when none does, those where the lines have amounts."""
    places = range(1, len(headings))
    lines = [cells for row in rows if len(cells := _filled(row.cells)) <= len(headings)]
    return [place for place in places if names_its_column(headings[place])] or [
        place for place in places if holds_amounts(headings[place], [cells[place] for cells in lines if place < len(cells)])]


def _put_right(cells: Sequence[str], width: int, amounts: Collection[int]) -> Optional[List[str]]:
    """The cells in no more columns than there are headings, or None where that is not certain.

    A name that is split at its commas is joined again, and remarks beyond the last heading are left out.
    """
    split = _after_a_space(cells)
    if not _has_amounts(cells):
        return _joined(cells, split)[:width]
    texts = _texts_after_a_text(cells)
    for places in (split, [], texts) if amounts or not texts else ():
        row = _joined(cells, places)
        if len(row) >= width and not any(map(is_amount, row[width:])) and not any(is_text(text_of(row[place])) for place in amounts):
            return row[:width]
    return None


def _in_columns(rows: Sequence[_Row], headings: Sequence[str], separator: str) -> Iterator[List[str]]:
    """The cells of these lines, none of them with more than there are headings."""
    amounts = _amount_places(headings, rows[:LINES_READ])
    for row in rows:
        if len(row.cells) <= len(headings):
            yield row.cells
        elif (cells := _put_right(row.cells, len(headings), amounts)) is not None:
            yield cells
        else:
            raise ValueError(f"Line {row.start + 1} (\"{next(filter(is_text, map(text_of, row.cells)), row.cells[0])[:60]}\") has more cells than "
                             f"there are headings. Put every name and amount that holds {_SEPARATORS[separator]} in quotation marks, "
                             "or upload the file as .xlsx.")


def _table(part: Part, rows: Sequence[_Row], separator: str) -> pd.DataFrame:
    lines = [rows[place] for place in part.lines]
    widths = Counter(len(_filled(row.cells)) for row in lines[:LINES_READ])
    headings = part.headings or [""] * max(widths, key=lambda width: (width > 1, widths[width]), default=0)
    text = io.StringIO()
    csv.writer(text, delimiter=separator, lineterminator="\n").writerows(_in_columns(lines, headings, separator))
    if not text.getvalue().strip():
        return pd.DataFrame(columns=column_names(headings))
    return pd.read_csv(io.StringIO(text.getvalue()), dtype=str, sep=separator, header=None, names=column_names(headings), index_col=False)


def _text(path: Path) -> str:
    in_utf_16 = path.read_bytes()[:2] in (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)
    for encoding in ("utf-16",) if in_utf_16 else ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return path.read_text(encoding=encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError(f"Could not decode CSV file '{path.name}'.")


def read_csv(path: Path) -> List[pd.DataFrame]:
    """The tables in the file, each from its headings on and with the titles above them in its `attrs`."""
    lines = io.StringIO(_text(path)).readlines()
    if not any(line.strip() for line in lines):
        raise ValueError(f"CSV file is empty: {path.name}")
    separator = _separator(lines)
    rows = list(_rows(lines, separator))
    parts = parts_of([row.cells for row in rows])
    return [with_titles(_table(part, rows, separator), part, parts[0], [row.cells for row in rows]) for part in parts]
