"""
columns.py - What the columns of a table hold, and the table with the names of its lines in the first column.

Many files number their lines or put an account code or a group before the names. Others spread the names over several
columns, one for each level. The columns to the left of the amounts are therefore read together.
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import date
from typing import Any, Dict, Iterable, List, Optional, Sequence

import pandas as pd

from financial_engine.core.fiscal_years import names_a_forecast, names_this_or_last_year, time_order, year_end
from src.ingestion.headings import names_its_column, text_of
from src.ingestion.lines import Series, is_mark
from src.ingestion.normalizer import _parse_financial_number, fields_named, names_a_line
from src.ingestion.tally_groups import looks_like_tally

# Columns of numbers that are not amounts: "Note No.", "Sr. No.", "Schedule", "GL Code", "Page", or the year of each line.
_REFERENCE = re.compile(r"^\W*(?:notes?|sch(?:edule)?|annex(?:ure)?|ref(?:erence)?|page|pg|sheet|(?:s(?:e?r|l)?\.?\s*)?no|serial|(?:\w+\s+)?code)\b",
                        re.IGNORECASE)
_YEAR_OF_THE_LINE = re.compile(r"^\W*(?:\w+\s+)?(?:year|period|date|month|quarter)\W*$", re.IGNORECASE)
_PERIOD = re.compile(
    r"(fy\s*\d{2,4}|20\d{2}|19\d{2}|q[1-4]|\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[-/\s]?\d{2,4}|\d{1,2}[-/](mar|dec|jun|sep|\d{1,2})[-/]\d{2,4})",
    re.IGNORECASE)
_LINES_COMPARED = 300  # enough to see which column has the names
_ONCE = frozenset({"revenue", "total_assets"})  # what one set of accounts gives a single time


class SeveralAccounts(ValueError):
    """A table with the accounts of several companies or years one below the other."""


def column_names(headings: Sequence[str]) -> List[str]:
    """A name of its own for every column: of two with the same name, only the first would be read."""
    seen: Counter[str] = Counter()
    names = []
    for place, heading in enumerate(headings):
        name = heading or f"col_{place}"
        seen[name] += 1
        names.append(name if seen[name] == 1 else f"{name} ({seen[name]})")
    return names


def tidy(df: pd.DataFrame) -> pd.DataFrame:
    """The table without blanks around its texts and without empty lines and columns. Its `attrs` are kept."""
    table = df.copy()
    table.columns = [str(heading).strip() for heading in df.columns]
    for heading in table.columns:
        cells = table[heading].apply(lambda cell: cell.strip() if isinstance(cell, str) else cell)
        table[heading] = cells.replace({"": None, "nan": None, "NaN": None, "None": None})
    table = table.dropna(how="all").dropna(axis=1, how="all").reset_index(drop=True)
    table.attrs = dict(df.attrs)
    return table


def is_amount(text: str) -> bool:
    return _parse_financial_number(text) is not None


def is_text(text: str) -> bool:
    return bool(text) and not is_amount(text)


def is_reference(heading: str) -> bool:
    """Whether the column below this heading is for the numbers of notes, lines or pages, or for the year of each line."""
    return bool(_REFERENCE.search(heading) or (_YEAR_OF_THE_LINE.search(heading) and not names_its_column(heading)))


def holds_amounts(heading: str, cells: Iterable[Any]) -> bool:
    """Whether a column is one of amounts: it has some, no more texts than amounts, and is not for notes or serial numbers."""
    if is_reference(heading):
        return False
    texts = [text for text in map(text_of, cells) if text]
    amounts = sum(map(is_amount, texts))
    return 0 < amounts >= len(texts) - amounts


def period_columns(df: pd.DataFrame) -> List[str]:
    """The headings of the years in a table that has its names in the first column, from the oldest to the latest."""
    headings = [str(heading) for heading in df.columns]
    # The first column holds the names, even when the title above them names a year.
    periods = [heading for heading in headings[1:] if _PERIOD.search(heading) or year_end(heading) is not None]
    if not periods:
        # No heading names a year. Texts and note or serial numbers are not amounts.
        amounts = [heading for place, heading in enumerate(headings[1:], start=1) if holds_amounts(heading, df.iloc[:, place])]
        periods = [heading for heading in amounts if names_this_or_last_year(heading)] or amounts
    return [periods[place] for place in time_order(periods)]


def reported_only(df: pd.DataFrame) -> pd.DataFrame:
    """The table without its forecast years, which the `notes` of its `attrs` then name. A table with no other years keeps them."""
    dated = [str(heading) for heading in df.columns[1:] if year_end(str(heading)) is not None]
    ahead = [heading for heading in dated if names_a_forecast(heading) or year_end(heading) > date.today().year]
    if not ahead or len(ahead) == len(dated):
        return df
    table = df.drop(columns=ahead)
    table.attrs = {**df.attrs, "notes": [f"The forecast years in the file ({', '.join(ahead)}) are left out: the model makes its own forecast "
                                         "from the reported years."]}
    return table


def _first_amounts(df: pd.DataFrame) -> int:
    """Where the amounts begin: at the first column of them that names its year, or at the first one if none does."""
    headings = [str(heading) for heading in df.columns]
    places = [place for place in range(1, len(headings)) if holds_amounts(headings[place], df.iloc[:, place])]
    dated = [place for place in places if names_its_column(headings[place])]
    return next(iter(dated or places), 1)


def _column_of_names(left: Sequence[Sequence[str]], headings: Sequence[str]) -> int:
    """The column that names the most lines. When no name is known, the first one with texts that are not codes."""
    def standing(place: int) -> tuple[int, bool, int]:
        texts = {text for text in left[place][:_LINES_COMPARED] if is_text(text)}
        return sum(map(names_a_line, texts)), bool(texts) and not _REFERENCE.search(headings[place]), -place

    return max(range(len(left)), key=standing)


def _name_in(cells: Sequence[str]) -> str:
    """The name among the texts to the left of the amounts. A mark such as "(a)" or a number is better than no name."""
    texts = [text for text in cells if is_text(text)]
    return next((text for text in [*(text for text in texts if not is_mark(text)), *texts, *cells] if text), "")


def _named_twice(names: Sequence[str], table: pd.DataFrame) -> Optional[str]:
    """The name of a line that a set of accounts has only once, but this table has with other amounts further down."""
    found: Dict[str, Series] = {}
    for name, cells in zip(names, table.itertuples(index=False)):
        amounts = [_parse_financial_number(cell) for cell in cells]
        if name and any(amount is not None for amount in amounts) and _ONCE & fields_named(name.lower()):
            if found.setdefault(name.lower(), amounts) != amounts:
                return name
    return None


def names_first(df: pd.DataFrame) -> pd.DataFrame:
    """The table with the names of its lines in the first column. What stands beside them is kept as `banner_text`."""
    start = _first_amounts(df)
    if start < 2:
        return df
    headings = [str(heading) for heading in df.columns[:start]]
    left = [[text_of(cell) for cell in df.iloc[:, place]] for place in range(start)]
    best = _column_of_names(left, headings)
    # A total may stand in the column before or after the names of the other lines.
    beside = [*reversed(left[:best]), *left[best + 1:]]
    names = [_name_in(row) for row in zip(left[best], *beside)]
    in_place = names == left[0]
    if in_place and not any(map(_YEAR_OF_THE_LINE.search, headings)):
        return df
    table = df.iloc[:, start:].copy()
    repeated = _named_twice(names, table)
    table.insert(0, headings[best], [name or None for name in names], allow_duplicates=True)
    if repeated and not looks_like_tally(table):
        raise SeveralAccounts(f"\"{repeated}\" comes twice with different amounts, so the file seems to hold several sets of accounts one below "
                              "the other. Upload the accounts of one company, with a column for each year.")
    if in_place:
        return df
    texts = dict.fromkeys(text for column in beside for text in column if is_text(text))
    table.attrs = {**df.attrs, "banner_text": [*df.attrs.get("banner_text", []), *headings, *texts]}
    return table
