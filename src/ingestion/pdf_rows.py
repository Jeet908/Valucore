"""
pdf_rows.py - The lines of a PDF as rows of cells, so that they can be read like those of a sheet.

Names and headings that run over several lines are put together again.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from functools import cached_property
from itertools import pairwise
from statistics import median
from typing import Dict, FrozenSet, Iterable, List, Optional, Sequence, Tuple

from src.ingestion.columns import is_reference
from src.ingestion.headings import NOTE, NUMBER, names_its_column
from src.ingestion.normalizer import names_a_line
from src.ingestion.pdf_columns import Columns, Span, blocks_of, columns_of, settled, with_amounts, with_empty_years
from src.ingestion.pdf_words import Line, Word

# As a share of the height of a line.
_OVERLAP = 0.3  # from here on, two lines stand beside each other and not one below the other
_NEXT_LINE, _NEXT_HEADING = 0.6, 0.8  # the most space between the lines of a name and of a heading
_SPACE = 0.25  # between two words
_CLOSER = 0.12  # by how much less space there is between the lines of a name than between those of the table
_MOVED = 3  # points between the places of a heading on two pages, from which on it is not in the same column

_BEGINS_IN_BETWEEN = re.compile(r"(?:and|or|of|&)\b", re.IGNORECASE)
_GOES_ON = re.compile(r"\(?(?![ivx]+\W)[a-z]{2,}")
_UNFINISHED = re.compile(r"(?:\b(?:and|or|of|for|from|to|the|in|on|by|with|than|before|after|per|at|as)|[,&/(\u2013-])$", re.IGNORECASE)
_WITHOUT_ITS_NOUN = re.compile(r"\b(?:total|other|deferred|current|net|gross|comprehensive|financial|tangible|intangible|fixed|trade|operating)$",
                               re.IGNORECASE)
_NO_NAME_BY_ITSELF = re.compile(r"(?:expenses?|equivalents|consumed|equipment)", re.IGNORECASE)
# What may stand alone above the only column of amounts: "As at 31 March 2025", "Jan - Dec 2025", "Total".
_LABEL = re.compile(
    r"\W*(?:as (?:at|on|of)\b|(?:for )?(?:the )?(?:year|period)\b|f\.?y(?![a-z])|\d|[a-z]{3,9}\.? (?:\d|[-\u2013] )|total$|amount\b|rs\b|inr\b|usd\b"
    r"|[\u20b9$])", re.IGNORECASE)


@dataclass(frozen=True)
class _Row:
    """A line in columns, or several that belong together."""

    page: int
    top: float
    bottom: float
    texts: Tuple[str, ...]
    is_of_accounts: bool
    is_nameless: bool
    is_a_name: bool  # and nothing but one
    stretches: bool = False
    first: Optional[Word] = None  # the first word of the name
    last: Optional[Word] = None  # the last word of the name

    @cached_property
    def filled(self) -> FrozenSet[int]:
        return frozenset(place for place, text in enumerate(self.texts) if text)


def _heads_numbers(text: str) -> bool:
    """Whether a text may be one line of the heading "Note No."."""
    return bool(NOTE.fullmatch(text) or NUMBER.fullmatch(text))


def _row(line: Line, columns: Columns) -> _Row:
    alone = len(line.cells) == 1 and not line.amounts
    texts = [""] * len(columns.spans)
    names: List[Word] = []
    for cell in line.cells:
        if cell in line.amounts:
            place = columns.place_of_amount(cell)
        else:  # a title in the middle of the page stands above the amounts by chance
            place = columns.names if alone and not (_LABEL.match(cell.text) or _heads_numbers(cell.text)) else columns.place(cell)
        texts[place] = f"{texts[place]} {cell.text}".strip()
        names += cell.words if place == columns.names else ()
    filled = {place for place, text in enumerate(texts) if text}
    return _Row(line.page, line.top, line.bottom, tuple(texts), line.is_of_accounts, columns.names not in filled,
                not line.is_of_accounts and columns.names in filled and filled.isdisjoint(columns.amounts),
                any(map(columns.stretches_over_several, line.cells)), names[0] if names else None, names[-1] if names else None)


def _joined(above: _Row, below: _Row) -> _Row:
    texts = tuple(" ".join(filter(None, pair)) for pair in zip(above.texts, below.texts))
    return replace(above, top=min(above.top, below.top), bottom=max(above.bottom, below.bottom), texts=texts,
                   is_of_accounts=above.is_of_accounts or below.is_of_accounts, is_nameless=above.is_nameless and below.is_nameless,
                   is_a_name=above.is_a_name and below.is_a_name, first=above.first or below.first, last=below.last or above.last)


def _height(row: _Row) -> float:
    word = row.first or row.last
    return word.height if word else row.bottom - row.top


def _space_between(above: _Row, below: _Row) -> float:
    """The space between two rows as a share of the height of a line, below zero where they stand beside each other."""
    return (below.top - above.bottom) / min(_height(above), _height(below)) if above.page == below.page else float("inf")


def _years_named(row: _Row, columns: Columns) -> bool:
    """Whether the row says of each column of amounts it stands above which year it is for."""
    over = [row.texts[place] for place in columns.amounts & row.filled if not is_reference(row.texts[place])]
    return bool(over) and all(map(names_its_column, over))


def _is_part_of_note_no(row: _Row, heading: _Row, columns: Columns) -> bool:
    """Whether a row beside a heading holds nothing but "Note" or "No.", and not above one of the years."""
    places = row.filled - {columns.names}
    return row.filled == places and len(places) == 1 and all(
        _heads_numbers(row.texts[place]) and not names_its_column(heading.texts[place]) for place in places)


def _heads_too(above: _Row, heading: _Row, columns: Columns) -> bool:
    """Whether a row is the upper part of the heading below it."""
    if above.stretches or above.is_of_accounts or (columns.names in above.filled and columns.names in heading.filled):
        return False
    space = _space_between(above, heading)
    if space > _NEXT_HEADING:
        return False
    if space < -_OVERLAP or _is_part_of_note_no(above, heading, columns):
        return True
    if _years_named(heading, columns):
        return len(columns.amounts & above.filled) > 1
    return len(above.filled) > 1 or any(names_its_column(above.texts[place]) for place in columns.amounts & above.filled)  # "2024-25" above "(Rs.)"


def _heads_still(heading: _Row, below: _Row, columns: Columns) -> bool:
    """Whether a row is the lower part of the heading above it, which has more lines above one year than above the others."""
    return below.filled <= columns.amounts and not below.stretches and _space_between(heading, below) <= _NEXT_HEADING


def _with_whole_heading(rows: Sequence[_Row], columns: Columns) -> Tuple[List[_Row], List[_Row]]:
    """These rows, which stand between two lines of amounts, up to the end of their heading, and those below it."""
    bottom = next((place for place in reversed(range(len(rows))) if len(rows[place].filled) > 1 and rows[place].filled & columns.amounts
                   and not rows[place].stretches), None)
    if bottom is None:
        return [], list(rows)
    top, heading = bottom, rows[bottom]
    while bottom + 1 < len(rows) and _heads_still(heading, rows[bottom + 1], columns):
        bottom, heading = bottom + 1, _joined(heading, rows[bottom + 1])
    while top and _heads_too(rows[top - 1], heading, columns):
        top, heading = top - 1, _joined(rows[top - 1], heading)
    return [*rows[:top], heading], list(rows[bottom + 1:])


def _surely_goes_on(above: _Row, below: _Row, names: int, in_small_letters: bool) -> bool:
    """Whether the words alone show that the name above goes on below: "Property, plant and", "equipment"."""
    name, more = above.texts[names], below.texts[names]
    return name.count("(") > name.count(")") or bool(_UNFINISHED.search(name) or _BEGINS_IN_BETWEEN.match(more)) or (
        bool(_GOES_ON.match(more)) and not in_small_letters)


def _stand_beside(above: _Row, below: _Row) -> bool:
    """Whether one row holds the amounts for a name of two lines, printed at half the height between them."""
    if not (above.is_nameless or below.is_nameless) or (above.is_of_accounts and below.is_of_accounts):
        return False
    return _space_between(above, below) < -_OVERLAP


def _may_be_one_name(above: _Row, below: _Row) -> bool:
    if (above.is_of_accounts and below.is_of_accounts) or not all(row.is_a_name or row.is_of_accounts for row in (above, below)):
        return False
    return bool(above.last and below.first) and _space_between(above, below) <= _NEXT_LINE


@dataclass(frozen=True)
class _Names:
    """How the names are printed in a table."""

    column: int
    edge: float  # where the longest one ends
    space: float  # between two lines of accounts
    in_small_letters: bool
    wrapped: Tuple[float, ...]  # the spaces inside of the names that surely run over several lines
    amounts_first: FrozenSet[bool]  # whether those have their amounts beside the first line or beside the last one, if that is known

    @classmethod
    def of(cls, rows: Sequence[_Row], columns: Columns) -> _Names:
        named = [row for row in rows if row.is_of_accounts and row.first and row.last]
        spaces = [_space_between(above, below) for above, below in pairwise(rows) if above in named and below in named and above.page == below.page]
        in_small_letters = 2 * sum(row.texts[columns.names][:1].islower() for row in named) > len(named)
        wrapped = [(above, below) for above, below in pairwise(rows) if (above.is_of_accounts or below.is_of_accounts)
                   and _may_be_one_name(above, below) and _surely_goes_on(above, below, columns.names, in_small_letters)]
        in_the_middle = any(_stand_beside(above, below) for above, below in pairwise(rows))
        return cls(columns.names, max((row.last.right for row in named if row.last), default=0), median(spaces) if spaces else 0, in_small_letters,
                   tuple(_space_between(*lines) for lines in wrapped), frozenset(above.is_of_accounts for above, _ in wrapped if not in_the_middle))

    def has_room_for(self, word: Word, last: Word) -> bool:
        """Whether the next word would have fitted in the column, so that there was no need for a new line."""
        return last.right + _SPACE * last.height + word.right - word.left <= self.edge

    def are_one(self, above: _Row, below: _Row) -> bool:
        """Whether the name in the row above goes on in the row below."""
        if above.is_nameless or below.is_nameless:
            return _stand_beside(above, below)
        if not _may_be_one_name(above, below) or above.texts[self.column].endswith(":"):
            return False
        if _surely_goes_on(above, below, self.column, self.in_small_letters):
            return True
        if self.amounts_first and (above.is_of_accounts or below.is_of_accounts) and above.is_of_accounts not in self.amounts_first:
            return False
        # The lines of a name stand closer together than two lines of accounts, unless there is no more space between those.
        closer = _space_between(above, below) < self.space - _CLOSER
        if not (above.last and below.first) or self.has_room_for(below.first, above.last):
            return closer and self._make_a_known_name(above, below)
        if closer:
            return True
        stand_alike = not any(space < self.space - _CLOSER for space in self.wrapped)
        return stand_alike and (above.is_of_accounts or below.is_of_accounts) and self._make_a_known_name(above, below)

    def _make_a_known_name(self, above: _Row, below: _Row) -> bool:
        name, more = above.texts[self.column], below.texts[self.column]
        if below.is_of_accounts and (_WITHOUT_ITS_NOUN.search(name) or _NO_NAME_BY_ITSELF.fullmatch(more)):
            return True
        on_its_own = names_a_line(name if above.is_of_accounts else more)
        return names_a_line(f"{name} {more}") and not on_its_own and (bool(self.wrapped) or not names_a_line(name))


def _with_whole_names(rows: Sequence[_Row], columns: Columns, headings: FrozenSet[int]) -> List[_Row]:
    names = _Names.of([row for place, row in enumerate(rows) if place not in headings], columns)
    whole: List[_Row] = []
    for place, row in enumerate(rows):
        if whole and headings.isdisjoint((place - 1, place)) and names.are_one(whole[-1], row):
            whole[-1] = _joined(whole[-1], row)
        else:
            whole.append(row)
    return whole


def _rows(lines: Sequence[Line], spans: Sequence[Span]) -> List[List[str]]:
    seen = columns_of(lines, spans)
    apart = [settled(line, seen) for line in lines]
    columns = columns_of(apart, with_empty_years(apart, spans))
    rows: List[_Row] = []
    between: List[_Row] = []
    headings = set()
    for row in (_row(line, columns) for line in apart):
        if not row.is_of_accounts:
            between.append(row)
            continue
        above, below = _with_whole_heading(between, columns)
        rows += above
        headings |= {len(rows) - 1} if above else set()
        rows += [*below, row]
        between = []
    return [list(row.texts) for row in _with_whole_names([*rows, *between], columns, frozenset(headings))]


def rows_of(lines: Sequence[Line]) -> List[Tuple[int, List[List[str]]]]:
    """The lines as rows of cells, with the page they begin on. Where the columns move, the rows below are given apart."""
    return [(block[0].page, _rows(block, spans)) for block, spans in blocks_of(lines) if block]


def _places_of_years(lines: Iterable[Line]) -> Dict[str, Span]:
    """Where the first headings that name two or more years stand."""
    named = ({cell.text: (cell.left, cell.right) for cell in line.cells if names_its_column(cell.text)} for line in lines if not line.is_of_accounts)
    return next((places for places in named if len(places) > 1), {})


def stand_in_the_same_columns(lines: Sequence[Line], before: Sequence[Line]) -> bool:
    """Whether the first amounts of these lines stand below the last ones of those before, and the same headings in the same places."""
    ours, theirs = _places_of_years(lines), _places_of_years(before)
    if any(min(abs(one - other) for one, other in zip(ours[text], theirs[text])) > _MOVED for text in ours.keys() & theirs.keys()):
        return False
    spans = blocks_of(before)[-1][1]
    first = next((line for line in lines if line.amounts), None)
    wider = with_amounts(spans, first) if first else None
    return wider is not None and len(wider) == len(spans)
