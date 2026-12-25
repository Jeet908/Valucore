"""
Which line of a table holds the headings.

Accounts often start with the company's name, its address and the name of the report. The heading is the line above
the table that says best what the columns of amounts are, so those columns are found first.
"""
from __future__ import annotations

import re
from itertools import pairwise
from typing import Any, Collection, List, Optional, Sequence, Tuple

from financial_engine.core.fiscal_years import names_this_or_last_year, year_end
from src.ingestion.normalizer import NO_AMOUNT, _parse_financial_number, names_a_line

LINES_READ = 50
YEAR = re.compile(r"(?:19|20)\d{2}")
DEBIT_OR_CREDIT = re.compile(r"\b(?:debit|credit)\b|^\W*(?:dr|cr)\W*$", re.IGNORECASE)
# What stands above the names of the lines: "Particulars (Rs in lakhs)" or "Account Name", but not "Accounts receivable".
_OVER_NAMES = re.compile(r"\W*(?:(?:particular|description|line item|ledger|metric|parameter)s?\b"
                         r"|(?:account|item)s?(?: (?:name|head|code))?\W*$)", re.IGNORECASE)
# What stands above the numbers of the notes. On two lines, that is "Note" and "No.".
NOTE = re.compile(r"(?:notes?|sch(?:edule)?|annex(?:ure)?|ref)\.?(?: ?nos?\.?)?", re.IGNORECASE)
NUMBER = re.compile(r"nos?\.?", re.IGNORECASE)

# How well a line heads the columns of amounts, compared from the left. The first number is 2 when it names two or more
# of them, by year or as debit and credit, 1 when it has a text above each of them and 0 when only above some.
_Rank = Tuple[int, int, int, int]
_NO_HEADING: _Rank = (0, 0, 0, 0)


def text_of(cell: Any) -> str:
    """The text of a cell, empty where it holds nothing or only a mark such as "-" for no amount."""
    text = str(cell).strip()
    return "" if text.lower() in NO_AMOUNT else text


def amount_columns(cells: Sequence[str]) -> List[int]:
    """The columns where a line has an amount. The first column is for names, and 2024 beside 2025 are years.

    Twice the same number beside a name is an amount that has not changed, such as a share capital of 2000.
    """
    if _OVER_NAMES.match(next(filter(None, cells), "")):
        return []
    columns = [column for column, cell in enumerate(cells) if column and _parse_financial_number(cell) is not None]
    years = [int(cells[column]) for column in columns if YEAR.fullmatch(cells[column])]
    unchanged = len(years) > 1 and len(set(years)) == 1 and any(cell and _parse_financial_number(cell) is None for cell in cells)
    only_years = len(years) == len(columns) and not unchanged and all(abs(year - following) < 2 for year, following in pairwise(years))
    return [] if only_years else columns


def names_its_column(cell: str) -> bool:
    """Whether a heading says what the amounts below it are, by a year or as debit and credit."""
    return year_end(cell) is not None or names_this_or_last_year(cell) or bool(DEBIT_OR_CREDIT.search(cell))


def _rank(place: int, cells: Sequence[str], columns: Collection[int]) -> _Rank:
    above = [cell for column, cell in enumerate(cells) if cell and column in columns]
    if not above:
        return _NO_HEADING
    beside = [cell for cell in cells[:min(columns)] if cell]
    named, over_names = sum(map(names_its_column, above)), any(map(_OVER_NAMES.match, beside))
    if named < 2:
        return int(len(above) == len(columns)), len(above), named + over_names, -place
    # The lower of two such lines is the heading, unless it has a name of its own, such as "Assessment Year".
    nameless = over_names or not beside
    return 2, named, nameless, place if nameless else -place


def heading_row(rows: Sequence[Sequence[str]]) -> Optional[int]:
    """The position of the line that heads the columns of amounts, or None when no line does."""
    lines = [[text_of(cell) for cell in row] for row in rows[:LINES_READ]]
    amounts = [amount_columns(cells) for cells in lines]
    # In a table that is not filled in yet, any column after the names may be one for amounts.
    columns = {column for found in amounts for column in found} or set(range(1, max(map(len, lines), default=0)))
    best, best_rank = None, _NO_HEADING
    for place, (cells, found) in enumerate(zip(lines, amounts)):
        if found:
            # The better the heading found so far, the less it takes to see that the table has begun.
            if best_rank[0] + (len(found) > 1) + any(map(names_a_line, cells)) > 1:
                break
        elif (rank := _rank(place, cells, columns)) > best_rank:
            best, best_rank = place, rank
    return best
