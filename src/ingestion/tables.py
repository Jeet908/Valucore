"""
tables.py - The tables among the lines of a sheet or a CSV file.

A file may hold several tables one below the other, such as the statement of income, the quarters and the balance sheet. Each
begins at a line of headings. The same headings further down only mark the next page.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from itertools import zip_longest
from typing import Any, Dict, List, Optional, Sequence, Tuple

import pandas as pd

from financial_engine.core.fiscal_years import names_a_forecast, same_year
from src.ingestion.columns import column_names, is_reference
from src.ingestion.headings import LINES_READ, NOTE, NUMBER, YEAR, amount_columns, heading_row, names_its_column, text_of
from src.ingestion.normalizer import names_a_line

# Nothing but what stands above the names of the lines, such as "Particulars" or "Account name (Rs in lakhs)".
_OVER_NAMES = re.compile(r"\W*(?:particular|description|line item|ledger|metric|parameter|account|item)s?(?: (?:name|head|code)s?)?\W*(?:\(.*\)\W*)?",
                         re.IGNORECASE)


@dataclass(frozen=True)
class Part:
    """A table by the places of its lines. It has no headings where a file begins with the amounts."""

    titles: Tuple[int, ...]  # the lines above its headings
    headings: Tuple[str, ...]
    lines: Tuple[int, ...]


def _heads_a_table(row: Sequence[Any], headings: Sequence[str]) -> bool:
    """Whether a line further down has headings: it names two years, stands above names or has more columns than the table so far."""
    cells = [text_of(cell) for cell in row]
    if sum(map(bool, cells)) < 2 or amount_columns(cells):
        return False
    years = [cell for cell in cells if YEAR.fullmatch(cell)]
    if years and any(map(names_a_line, cells)) and not set(years) <= set(headings):
        return False  # a share capital of 2000 and 2001, and not "Revenue" above the years of the next page
    if sum(map(names_its_column, cells[1:])) > 1 or any(map(_OVER_NAMES.fullmatch, cells)):
        return True
    # In a CSV file, a text after a comma and a space mostly goes on from the cell before.
    columns = sum(bool(text) and not str(cell).startswith(" ") for cell, text in zip(row, cells))
    return columns > sum(map(bool, headings)) > 0


def _over_amounts(headings: Sequence[str]) -> Dict[int, str]:
    """The headings of the columns of amounts, by their place."""
    texts = {place: text_of(heading) for place, heading in enumerate(headings) if place and text_of(heading)}
    named = {place: text for place, text in texts.items() if names_its_column(text)}
    return named or {place: text for place, text in texts.items() if not is_reference(text) and not _OVER_NAMES.fullmatch(text)}


def _have_the_same_columns(headings: Sequence[str], others: Sequence[str]) -> bool:
    ours, theirs = _over_amounts(headings), _over_amounts(others)

    def alike(one: str, other: str) -> bool:
        return one.casefold() == other.casefold() or same_year(one, other) or not (names_its_column(one) or names_its_column(other))

    return not theirs or (ours.keys() == theirs.keys() and all(alike(ours[place], theirs[place]) for place in theirs))


def _status(cells: Sequence[str], places: Sequence[int]) -> Dict[int, str]:
    """What a line such as "Audited, Estimated, Projected" says of each year. In merged cells only the first has the text."""
    said, last = {}, ""
    for place in places:
        last = (cells[place] if place < len(cells) else "") or last
        said[place] = last
    return said if len(set(said.values()) - {""}) > 1 and not amount_columns(cells) else {}


def _headings(rows: Sequence[Sequence[Any]], place: int) -> Tuple[str, ...]:
    """The headings on this line, with "(Projected)" added where the line above or below marks the year as a forecast."""
    headings = [str(cell).strip() for cell in rows[place]]
    years = list(_over_amounts(headings))
    for beside in (place - 1, place + 1):
        said = _status([text_of(cell) for cell in rows[beside]], years) if 0 <= beside < len(rows) else {}
        headings = [f"{heading} ({said[at]})" if at in said and names_a_forecast(said[at]) else heading for at, heading in enumerate(headings)]
    return tuple(headings)


def _first_headings(rows: Sequence[Sequence[Any]]) -> Optional[int]:
    """The line with the headings of the first table, found among the lines down to the next table."""
    def is_a_line_of_accounts(row: Sequence[Any]) -> bool:
        cells = [text_of(cell) for cell in row]
        return bool(amount_columns(cells)) and any(map(names_a_line, cells))

    begun = next((place for place, row in enumerate(rows[:LINES_READ]) if is_a_line_of_accounts(row)), LINES_READ)
    end = next((place for place, row in enumerate(rows[:LINES_READ]) if place > begun and _heads_a_table(row, ())), LINES_READ)
    return heading_row(rows[:end])


def _titles(part: Part, rows: Sequence[Sequence[Any]]) -> List[str]:
    """The texts above the headings of a table. "Note" is none where it is the upper line of the heading "Note No."."""
    found = []
    for place in part.titles:
        cells = [str(cell).strip() for cell in rows[place]]
        heads_columns = place == part.titles[-1] and sum(map(bool, cells)) > 1
        for column, (text, below) in enumerate(zip_longest(cells, part.headings[:len(cells)], fillvalue="")):
            heads_numbers = column and NOTE.fullmatch(text) and (NUMBER.fullmatch(below) or (heads_columns and not below))
            found += [text] if text and not heads_numbers else []
    return found


def with_titles(table: pd.DataFrame, part: Part, first: Part, rows: Sequence[Sequence[Any]], sheet: str = "") -> pd.DataFrame:
    """The table with its titles, and with those at the top of the sheet or file as well, since they are for every table below."""
    above, titles = [] if part is first else _titles(first, rows), _titles(part, rows)
    table.attrs = {"sheet": sheet, "titles": titles, "banner_text": [*above, *titles]}
    return table


def _table_from(rows: Sequence[Sequence[Any]], start: int) -> Tuple[Part, int]:
    """The table that begins at this line, and the line after its last one, where the headings of another table follow."""
    found = _first_headings(rows[start:])
    first = start if found is None else start + found + 1
    headings = () if found is None else _headings(rows, first - 1)
    end, amounts_end = len(rows), 0
    for place in range(first, len(rows)):
        if amount_columns([text_of(cell) for cell in rows[place]]):
            amounts_end = place + 1
        elif amounts_end and _heads_a_table(rows[place], headings):
            end = amounts_end
            break
    titles = range(start, first if found is None else first - 1)
    return Part(tuple(titles), headings, tuple(range(first, end))), end


def parts_of(rows: Sequence[Sequence[Any]]) -> List[Part]:
    """The tables among these lines, from the top."""
    table, end = _table_from(rows, 0)
    parts = [table]
    while end < len(rows):
        table, end = _table_from(rows, end)
        if _have_the_same_columns(parts[-1].headings, table.headings):
            page = parts.pop()
            table = Part(page.titles, page.headings, (*page.lines, *table.titles, *table.lines))
        parts.append(table)
    return parts


def _table(part: Part, first: Part, rows: Sequence[Sequence[str]], sheet: str) -> pd.DataFrame:
    headings = part.headings or [""] * max(map(len, rows), default=0)
    lines = [rows[place] for place in part.lines]
    return with_titles(pd.DataFrame(lines, columns=column_names(headings)), part, first, rows, sheet)


def tables_in(rows: Sequence[Sequence[str]], sheet: str) -> List[pd.DataFrame]:
    """The tables on a sheet or a page with these rows, each from its headings on and with its titles in its `attrs`."""
    parts = parts_of(rows)
    return [_table(part, parts[0], rows, sheet) for part in parts]
