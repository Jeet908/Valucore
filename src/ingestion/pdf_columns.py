"""
pdf_columns.py - Where the columns of a table on a PDF page are.

The amounts show it, since those of a year stand below each other. Texts that are printed so close together that they seem to
be one are then taken apart at the columns they stand in.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from itertools import takewhile
from typing import Collection, FrozenSet, Iterable, List, Optional, Sequence, Tuple

from src.ingestion.columns import is_amount, is_text
from src.ingestion.headings import names_its_column
from src.ingestion.pdf_words import Cell, Line, begins_an_amount

Span = Tuple[float, float]  # where a column begins and ends
_NOTE = re.compile(r"(?:notes?|sch(?:edule)?|annex(?:ure)?|ref)\.?(?: ?nos?\.?)?", re.IGNORECASE)
_IN_LINE_WITH = 0.4  # how far an amount may stand from the edge of its column, as a share of the height of a line


@dataclass(frozen=True)
class Columns:
    spans: Tuple[Span, ...]  # from left to right
    amounts: FrozenSet[int]
    names: int

    def place(self, cell: Cell) -> int:
        return _nearest(cell, self.spans)

    def place_of_amount(self, cell: Cell) -> int:
        places = sorted(self.amounts)
        shared = _best(cell, [self.spans[place] for place in places])
        return self.place(cell) if shared is None else places[shared]

    def stretches_over_several(self, cell: Cell) -> bool:
        return len(_below(cell, [self.spans[place] for place in self.amounts])) > 1


def _overlap(cell: Cell, span: Span) -> float:
    return min(cell.right, span[1]) - max(cell.left, span[0])


def _best(cell: Cell, spans: Sequence[Span]) -> Optional[int]:
    """The column this cell fits best. A heading may be wider than its column and reach over the names beside it."""
    def fit(place: int) -> Tuple[float, float, float]:
        shared, width = _overlap(cell, spans[place]), spans[place][1] - spans[place][0]
        return round(shared / max(min(cell.right - cell.left, width), 1), 2), shared, -width

    best = max(range(len(spans)), key=fit, default=None)
    return best if best is not None and _overlap(cell, spans[best]) > 0 else None


def _nearest(cell: Cell, spans: Sequence[Span]) -> int:
    """The column a cell stands in: the one it fits best, or else the next one that ends to the right of its middle."""
    shared = _best(cell, spans)
    if shared is not None:
        return shared
    middle = (cell.left + cell.right) / 2
    return next((place for place, (_, right) in enumerate(spans) if right >= middle), len(spans) - 1)


def _below(cell: Cell, spans: Iterable[Span]) -> List[Span]:
    """The columns that this cell covers for more than half."""
    return [span for span in spans if _overlap(cell, span) > (span[1] - span[0]) / 2]


def _wider(span: Span, cell: Cell) -> Span:
    return min(span[0], cell.left), max(span[1], cell.right)


def with_amounts(spans: Sequence[Span], line: Line) -> Optional[List[Span]]:
    """The columns of amounts with those of this line in them, or None where two of its amounts would share a column."""
    places = [_best(cell, spans) for cell in line.amounts]
    known = {place: cell for place, cell in zip(places, line.amounts) if place is not None}
    if len(known) < sum(place is not None for place in places):
        return None
    # A number that stands alone, such as that of the page, does not begin a column.
    new = [cell for place, cell in zip(places, line.amounts) if place is None] if len(line.cells) > 1 else []
    return [*(_wider(span, known[place]) if place in known else span for place, span in enumerate(spans)), *((cell.left, cell.right) for cell in new)]


def blocks_of(lines: Sequence[Line]) -> List[Tuple[Sequence[Line], List[Span]]]:
    """Runs of lines with the columns of their amounts. A new one begins where the amounts do not stand in the columns before."""
    blocks: List[Tuple[Sequence[Line], List[Span]]] = []
    spans: List[Span] = []
    start = end = 0
    for place, line in enumerate(lines):
        if not line.amounts:
            continue
        wider = with_amounts(spans, line)
        if wider is None:
            blocks.append((lines[start:end], spans))
            start, wider = end, with_amounts([], line) or []
        spans, end = wider, place + 1
    return [*blocks, (lines[start:], spans)]


def with_empty_years(lines: Iterable[Line], amounts: Sequence[Span]) -> List[Span]:
    """The columns of amounts, and one for every year that is named above them but has no amounts."""
    spans = list(amounts)
    for line in takewhile(lambda line: not line.is_of_accounts, lines):
        years = [cell for cell in line.cells if names_its_column(cell.text)]
        ordered = sorted(spans)
        places = [_nearest(cell, ordered) for cell in years] if ordered else []
        for place in {place for place in places if places.count(place) > 1}:
            alike = [cell for cell, own in zip(years, places) if own == place]
            heading = max(alike, key=lambda cell: _overlap(cell, ordered[place]))
            spans += [(cell.left, cell.right) for cell in alike if cell is not heading]
    return spans


def columns_of(lines: Iterable[Line], amounts: Sequence[Span]) -> Columns:
    """All columns, with those for texts where the lines with amounts have them."""
    texts: List[Span] = []
    named: Counter[int] = Counter()
    for cell in (cell for line in lines if line.amounts for cell in line.cells if cell not in line.amounts):
        place = _best(cell, [*texts, *amounts])
        if place is None:
            place = len(texts)
            texts.append((cell.left, cell.right))
        elif place < len(texts):
            texts[place] = _wider(texts[place], cell)
        if place < len(texts) and is_text(cell.text):
            named[place] += 1
    if not named:
        texts.append((float("-inf"), min((left for left, _ in amounts), default=0)))
        named[len(texts) - 1] += 1
    spans = sorted([*texts, *amounts])
    names = max(named, key=lambda place: (named[place], -texts[place][0]))
    return Columns(tuple(spans), frozenset(map(spans.index, amounts)), spans.index(texts[names]))


def _cut(cell: Cell, *places: int) -> List[Cell]:
    ends = [0, *places, len(cell.words)]
    return [Cell(cell.words[start:end]) for start, end in zip(ends, ends[1:])]


def _amount_apart(cell: Cell, columns: Columns) -> List[Cell]:
    """The cell in two where a name and an amount in one of the columns stand so close together that they seemed to be one."""
    if len(cell.words) < 2 or is_amount(cell.text):
        return [cell]

    near = _IN_LINE_WITH * cell.words[0].height
    spans = [columns.spans[place] for place in columns.amounts]

    def is_in(amount: Cell, span: Span) -> bool:
        in_line = min(abs(amount.left - span[0]), abs(amount.right - span[1])) <= near
        return in_line and is_amount(amount.text)

    start = len(cell.words) - 1
    while start > 1 and begins_an_amount(cell.words[start - 1].text):
        start -= 1
    name, last = _cut(cell, start)
    if _overlap(name, columns.spans[columns.names]) > 0 and any(is_in(last, span) and name.right <= span[0] + near for span in spans):
        return [name, last]
    first, rest = _cut(cell, 1)
    return [first, rest] if any(is_in(first, span) and rest.left >= span[1] - near for span in spans) else [cell]


def _in_equal_parts(cell: Cell, count: int) -> List[Cell]:
    length = len(cell.words) // count
    return _cut(cell, *range(length, len(cell.words), length)) if len(cell.words) % count == 0 else []


def _are_alike(parts: Sequence[Cell]) -> bool:
    return len({re.sub(r"\d", "", part.text) for part in parts}) == 1


def _name_years(parts: Sequence[Cell]) -> bool:
    return bool(parts) and all(names_its_column(part.text) for part in parts)


def _note_in(cell: Cell, columns: Columns) -> Optional[slice]:
    """Where "Note No." stands among other headings, with a column of its own below it."""
    beside_names = [span for place, span in enumerate(columns.spans) if place != columns.names]
    places = (slice(start, start + length) for length in (2, 1) for start in range(len(cell.words) - length + 1))
    return next((place for place in places if _NOTE.fullmatch((note := Cell(cell.words[place])).text) and _below(note, beside_names)), None)


def _headings_apart(cell: Cell, columns: Columns) -> List[Cell]:
    """The cell in as many as it holds headings, such as "31 March 2025 31 March 2024"."""
    note = None if _NOTE.fullmatch(cell.text) else _note_in(cell, columns)
    if note is not None:
        before, after = cell.words[:note.start], cell.words[note.stop:]
        left, right = ([] if not words else _headings_apart(Cell(words), columns) for words in (before, after))
        return [*left, Cell(cell.words[note]), *right]
    # The same words with another year each time are several headings, even where there are no amounts below one of them.
    repeated = (_in_equal_parts(cell, count) for count in range(len(cell.words), 1, -1))
    found = next((parts for parts in repeated if _name_years(parts) and _are_alike(parts)), None)
    if found:
        return found
    count = len(_below(cell, [columns.spans[place] for place in columns.amounts]))
    parts = _in_equal_parts(cell, count) if count > 1 else []
    return parts if parts and (_are_alike(parts) or _name_years(parts)) else [cell]


def _is_the_sign_of(minus: Cell, amount: Cell, spans: Collection[Span]) -> bool:
    """Whether a minus at the left of a column belongs to the amount. In a column, or before another one, it says that there is none."""
    return minus.is_a_minus and is_amount(amount.text) and not any(
        _overlap(minus, span) > 0 or (minus.right <= span[0] and span[1] <= amount.left) for span in spans)


def settled(line: Line, columns: Columns) -> Line:
    """The line with every name, heading and amount in a cell of its own, and with every minus sign beside its amount."""
    spans = [columns.spans[place] for place in columns.amounts]
    cells: List[Cell] = []
    for cell in (part for whole in line.cells for part in _amount_apart(whole, columns)):
        if cells and _is_the_sign_of(cells[-1], cell, spans):
            cells[-1] = Cell((*cells[-1].words, *cell.words))
        else:
            cells.append(cell)
    whole_line = Line(line.page, tuple(cells))
    if whole_line.is_of_accounts:
        return whole_line
    return Line(line.page, tuple(part for cell in cells for part in _headings_apart(cell, columns)))
