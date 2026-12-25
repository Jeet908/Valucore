"""
pdf_files.py - Reads the tables on the pages of a PDF.

Each page is read like a sheet of a workbook. A table that goes on overleaf is read as one.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, replace
from itertools import groupby
from pathlib import Path
from typing import FrozenSet, List, Optional, Sequence, Tuple

import pandas as pd
import pymupdf

from src.ingestion.headings import names_its_column
from src.ingestion.pdf_rows import rows_of, stand_in_the_same_columns
from src.ingestion.pdf_words import Cell, Line, lines_of
from src.ingestion.statements import titles_a_statement, titles_a_supporting_table
from src.ingestion.tables import tables_in

_GOES_ON = re.compile(r"\b(?:contd|cont|continued)\b", re.IGNORECASE)
_NAME_OF_THE_REPORT = re.compile(r"\bannual report\b", re.IGNORECASE)  # at the top of its pages, often with the year
_MOST_PAGES = 1000  # a page number is not larger
_MARGIN_LINES = 2  # at the top and at the bottom of a page, where its number may stand
_FEWEST_LINES = 3  # with less, a page of amounts may be anything
_SAME_HEIGHT = 2  # points between lines that stand beside each other on two pages
_MOST_LINES = 0.8  # the share of the lines that must do so


@dataclass(frozen=True)
class _Page:
    lines: Tuple[Line, ...]
    is_a_picture: bool

    @property
    def has_amounts(self) -> bool:
        return any(line.amounts for line in self.lines)


def _is_mostly_a_picture(page: pymupdf.Page) -> bool:
    return any(2 * abs(pymupdf.Rect(image["bbox"]) & page.rect) > abs(page.rect) for image in page.get_image_info())


def _read_page(page: pymupdf.Page) -> _Page:
    content = page.get_textpage(flags=pymupdf.TEXTFLAGS_WORDS)
    lines = lines_of(page.number + 1, page.get_text("dict", textpage=content)["blocks"], page.get_text("words", textpage=content))
    return _Page(tuple(lines), _is_mostly_a_picture(page))


def _pages(path: Path) -> List[_Page]:
    with pymupdf.open(path) as document:
        if document.is_encrypted:
            raise ValueError("PDF is password-protected/encrypted. Please upload an unlocked text-based PDF.")
        return [_read_page(page) for page in document]


def _holds_only_amounts(page: _Page) -> bool:
    lines = [line for line in page.lines if line.amounts]
    return len(lines) >= _FEWEST_LINES and all(len(line.cells) == len(line.amounts) for line in lines)


def _beside(page: _Page, other: _Page) -> Tuple[_Page, float]:
    """Both pages as one, with the second to the right of the first, and the share of their lines of accounts that then stand in one."""
    shift = max((cell.right for line in page.lines for cell in line.cells), default=0)
    lines, found = list(page.lines), 0
    for line in other.lines:
        moved = tuple(Cell(tuple(word._replace(left=word.left + shift, right=word.right + shift) for word in cell.words)) for cell in line.cells)
        place = next((place for place, each in enumerate(page.lines) if abs(each.top - line.top) < _SAME_HEIGHT), None)
        if place is None:
            lines.append(Line(line.page, moved))
        else:
            found += line.is_of_accounts and (page.lines[place].is_of_accounts or not page.has_amounts)
            lines[place] = Line(lines[place].page, (*lines[place].cells, *moved))
    of_accounts = max(sum(line.is_of_accounts for line in each.lines) for each in (page, other))
    return _Page(tuple(sorted(lines, key=lambda line: line.top)), page.is_a_picture), found / of_accounts


def _put_beside(pages: Sequence[_Page], amounts: Sequence[_Page]) -> List[_Page]:
    """The pages with these further columns beside them, or below them where they do not belong together."""
    best, best_share = [*pages, *amounts], _MOST_LINES
    for count in range(1, min(len(pages), len(amounts)) + 1):
        if len(amounts) % count:
            continue
        together, shares = list(pages[-count:]), []
        for place, page in enumerate(amounts):
            together[place % count], share = _beside(together[place % count], page)
            shares.append(share)
        if min(shares) >= best_share:
            best, best_share = [*pages[:-count], *together], min(shares)
    return best


def _with_all_columns(pages: Sequence[_Page]) -> List[_Page]:
    """The pages, with those that hold only amounts beside the names they are for: Excel prints a wide sheet like that."""
    whole: List[_Page] = []
    for only_amounts, run in groupby(pages, key=_holds_only_amounts):
        whole = _put_beside(whole, list(run)) if only_amounts else [*whole, *run]
    return whole


def _words_of(line: Line) -> FrozenSet[str]:
    """What tells a line from others, whatever the number of the page in it and on whichever side that stands."""
    return frozenset(re.sub(r"\d", "", word.text).casefold() for cell in line.cells for word in cell.words) - {""}


def _number_in(line: Line) -> Optional[int]:
    """The number of the page, if this line may give it: the only number in it, and not a large one."""
    numbers = [cell.text for cell in line.cells if cell.text.isdecimal()]
    return int(numbers[0]) if len(numbers) == 1 and len(line.amounts) < 2 and int(numbers[0]) < _MOST_PAGES else None


def _without_page_numbers(pages: Sequence[_Page]) -> List[_Page]:
    """The pages without the numbers that rise by one from page to page beside the same words, or beside none."""
    found = {(at, line): (_words_of(line), number - at) for at, page in enumerate(pages)
             for line in {*page.lines[:_MARGIN_LINES], *page.lines[-_MARGIN_LINES:]} if (number := _number_in(line)) is not None}
    times = Counter(found.values())

    def without(at: int, line: Line) -> Line:
        if (at, line) not in found or times[found[at, line]] < 2:
            return line
        return Line(line.page, tuple(cell for cell in line.cells if not cell.text.isdecimal()))

    return [replace(page, lines=tuple(line for each in page.lines if (line := without(at, each)).cells)) for at, page in enumerate(pages)]


def _above_the_amounts(lines: Sequence[Line]) -> List[Line]:
    first = next((place for place, line in enumerate(lines) if line.is_of_accounts), len(lines))
    return list(lines[:first])


def _goes_on(before: Sequence[Line], lines: Sequence[Line]) -> bool:
    """Whether a page goes on with the table of the page before: it has no headings and titles, or the same ones, or says so."""
    if not any(line.amounts for line in before) or not any(line.amounts for line in lines):
        return False
    known, years = set(map(_words_of, before)), {cell.text for line in before for cell in line.cells}
    above = _above_the_amounts(lines)
    new = [line for line in above if _words_of(line) not in known or any(names_its_column(cell.text) and cell.text not in years for cell in line.cells)]
    cells = [cell.text for line in new for cell in line.cells]
    if not new or any(map(_GOES_ON.search, cells)):
        return True
    if any(names_its_column(cell.text) for line in above for cell in line.cells) and any(map(titles_a_statement, cells)):
        return False  # the headings may be the same in all statements
    return not any(map(names_its_column, cells)) and not any(map(titles_a_supporting_table, cells)) and stand_in_the_same_columns(lines, before)


def _without_the_name_of_the_report(lines: Sequence[Line]) -> List[Line]:
    return [line for line in lines if line.amounts or not any(_NAME_OF_THE_REPORT.search(cell.text) for cell in line.cells)]


def _with_what_goes_on(pages: Sequence[_Page]) -> List[List[Line]]:
    """The lines of each page, with those of the pages after it that go on with its table."""
    whole: List[List[Line]] = []
    for page in pages:
        lines = _without_the_name_of_the_report(page.lines)
        if whole and _goes_on(whole[-1], lines):
            whole[-1] = [*whole[-1], *lines]
        else:
            whole.append(list(page.lines))
    return whole


def read_pdf(path: Path) -> List[pd.DataFrame]:
    """The tables on every page, each from its headings on and with its page and its titles in its `attrs`."""
    pages = _with_all_columns(_without_page_numbers(_pages(path)))
    if not any(page.has_amounts for page in pages):
        if any(page.is_a_picture for page in pages) or not any(page.lines for page in pages):
            raise ValueError("Scanned or image-only PDF detected (no selectable text). "
                             "Please export a text-based PDF, Excel (.xlsx), or CSV from your accounting software.")
        raise ValueError(f"No financial tables found in PDF: {path.name}")
    return [table for lines in _with_what_goes_on(pages) for page, rows in rows_of(lines) for table in tables_in(rows, f"page {page}")]
