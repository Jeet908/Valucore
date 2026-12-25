"""
pdf_words.py - The words on a PDF page as lines of cells.

A PDF holds no tables, only texts and where they stand. Words with no more than a blank between them make a cell, except that
two amounts never do: "13,200 12,000" are two years, however close together they are printed.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from functools import cached_property
from itertools import pairwise
from typing import Any, Iterable, List, Mapping, NamedTuple, Sequence, Tuple

from financial_engine.core.fiscal_years import continues_a_date
from src.ingestion.columns import is_amount, is_text
from src.ingestion.headings import YEAR, amount_columns, text_of

# How wide the space between two words of a cell may be, as a share of the height of a line. Words that the PDF does not
# print in one go are in one cell only when they stand close together.
_BLANK, _BLANK_BETWEEN_TEXTS = 0.75, 0.3
_SPACE_IN_AMOUNT = 1.1  # as a share of the width of a digit
_SAME_LINE = 0.35  # how far the middles of two words of a line may be apart
_SAME_PLACE = 0.15  # a text printed twice to make it bold

_LEADER = re.compile(r"[.\u2026_=*\u00b7-]{4,}")  # what fills the space up to the amount, or a line drawn with dashes
_BEFORE_AN_AMOUNT = re.compile(r"(?:rs\.?|inr|usd|eur|gbp|us\$|[$\u20b9\u20ac\u00a3\u00a5])?\(?", re.IGNORECASE)
_THOUSANDS, _HUNDREDS = re.compile(r"[(\u2212-]?\d{1,3}(?: \d{3})*"), re.compile(r"\d{3}(?:\.\d+)?\)?")
_LARGE = re.compile(r"[(\u2212-]?(?:\d{1,3}(?:,\d{2,3})+|\d{4,})(?:\.\d+)?\)?")
_MINUS = frozenset("-\u2212")
_MARK = re.compile(r"\(?(?:[ivx]{1,5}|[a-z])[.):]+", re.IGNORECASE)  # "(a)", which belongs to the name behind it, however far that stands
_BEGINS_A_NAME = re.compile(r"(?!(?:cr|dr)\b)[a-z]", re.IGNORECASE)


def begins_an_amount(text: str) -> bool:
    """Whether this stands before an amount and belongs to it: "$", "Rs." or an open bracket."""
    return bool(text and _BEFORE_AN_AMOUNT.fullmatch(text))


class Word(NamedTuple):
    """A word and its place. The run is the same for all words that the PDF prints in one go."""

    left: float
    top: float
    right: float
    bottom: float
    text: str
    run: Tuple[int, int]

    @property
    def middle(self) -> float:
        return (self.top + self.bottom) / 2

    @property
    def height(self) -> float:
        return self.bottom - self.top


@dataclass(frozen=True)
class Cell:
    words: Tuple[Word, ...]

    @cached_property
    def text(self) -> str:
        return " ".join(word.text for word in self.words)

    @property
    def left(self) -> float:
        return self.words[0].left

    @property
    def right(self) -> float:
        return max(word.right for word in self.words)

    @property
    def is_a_minus(self) -> bool:
        return self.text in _MINUS


@dataclass(frozen=True)
class Line:
    """A line of a page, with its cells from left to right."""

    page: int
    cells: Tuple[Cell, ...]

    @cached_property
    def texts(self) -> List[str]:
        return [text_of(cell.text) for cell in self.cells]

    @cached_property
    def amounts(self) -> Tuple[Cell, ...]:
        """The cells with an amount. Before a name, a number is that of the line."""
        nameless = [] if any(map(is_text, self.texts)) else [""]
        return tuple(self.cells[place - len(nameless)] for place in amount_columns([*nameless, *self.texts]))

    @cached_property
    def is_of_accounts(self) -> bool:
        """Whether this line has amounts, or marks such as "-" where they would stand."""
        return bool(self.amounts) or (len(self.cells) > 1 and "" in self.texts[1:])

    @property
    def top(self) -> float:
        return min(word.top for cell in self.cells for word in cell.words)

    @property
    def bottom(self) -> float:
        return max(word.bottom for cell in self.cells for word in cell.words)


def _upright(blocks: Sequence[Mapping[str, Any]], words: Iterable[Sequence[Any]]) -> List[Word]:
    """The words that run the way most of them do, turned so that they run from left to right. Others are stamps and margins."""
    ways = {(block["number"], place): (round(line["dir"][0]), round(line["dir"][1]))
            for block in blocks for place, line in enumerate(block.get("lines", []))}
    found = [(word, ways.get((word[5], word[6]), (1, 0))) for word in words]
    if not found:
        return []
    (across, down), _ = Counter(way for _, way in found if 0 in way).most_common(1)[0] if any(0 in way for _, way in found) else ((1, 0), 0)

    def turned(word: Sequence[Any]) -> Word:
        corners = [(x * across + y * down, y * across - x * down) for x, y in ((word[0], word[1]), (word[2], word[3]))]
        (left, right), (top, bottom) = (sorted(sides) for sides in zip(*corners))
        return Word(left, top, right, bottom, word[4], (word[5], word[6]))

    return [turned(word) for word, way in found if way == (across, down)]


def _without_leaders(word: Word) -> List[Word]:
    """The word without the dots that lead to an amount. "Sales.....840" is a name and an amount."""
    pieces = [found for found in re.finditer(r"\S+", _LEADER.sub(lambda dots: " " * len(dots[0]), word.text))]
    share = (word.right - word.left) / len(word.text)
    return [word._replace(text=piece[0], left=word.left + piece.start() * share, right=word.left + piece.end() * share) for piece in pieces]


def _in_lines(words: Iterable[Word]) -> List[List[Word]]:
    lines: List[List[Word]] = []
    for word in sorted(words, key=lambda word: word.middle):
        if lines and word.middle - lines[-1][0].middle <= _SAME_LINE * min(word.height, lines[-1][0].height):
            lines[-1].append(word)
        else:
            lines.append([word])
    return [_printed_once(sorted(line)) for line in lines]


def _printed_once(line: Sequence[Word]) -> List[Word]:
    kept: List[Word] = []
    for word in line:
        if not any(word.text == before.text and word.left - before.left < _SAME_PLACE * word.height for before in kept[-2:]):
            kept.append(word)
    return kept


def _is_a_space_away(before: Word, word: Word) -> bool:
    """Whether there is no more than a space between two groups of digits. It is not wider than a digit."""
    return word.left - before.right <= _SPACE_IN_AMOUNT * (word.right - word.left) / len(word.text)


def _splits_an_amount(before: str, word: str) -> bool:
    """Whether the space between these texts may stand inside of an amount: "14 800"."""
    return bool(_THOUSANDS.fullmatch(before) and _HUNDREDS.fullmatch(word))


def _belongs_to(words: Sequence[Word], word: Word, spaces_in_amounts: bool) -> bool:
    """Whether a word goes on with the cell of these words."""
    before, text = words[-1], " ".join(each.text for each in words)
    gap, height = word.left - before.right, min(word.height, before.height)
    if begins_an_amount(text.replace(" ", "")) and (is_amount(word.text.rstrip(")")) or begins_an_amount(word.text)):
        return True
    if _MARK.fullmatch(text) and _BEGINS_A_NAME.match(word.text) and not _MARK.fullmatch(word.text):
        return True
    if gap > (_BLANK if word.run == before.run else _BLANK_BETWEEN_TEXTS) * height:
        return word.text == ")" and text.count("(") > text.count(")") and is_amount(f"{text})")
    # "14,800 $ 13,100" are two amounts, and in "1,000 Inventories" the name is that of another line.
    if (is_amount(text) and begins_an_amount(word.text)) or (_LARGE.fullmatch(text) and _BEGINS_A_NAME.match(word.text)):
        return False
    if is_amount(before.text.lstrip("(")) and is_amount(word.text):
        return continues_a_date(text.rstrip(","), word.text) or (spaces_in_amounts and _is_a_space_away(before, word) and _splits_an_amount(text, word.text))
    return True


def _cells(words: Sequence[Word], spaces_in_amounts: bool) -> Tuple[Cell, ...]:
    cells: List[List[Word]] = []
    for word in words:
        if cells and _belongs_to(cells[-1], word, spaces_in_amounts):
            cells[-1].append(word)
        else:
            cells.append([word])
    return tuple(Cell(tuple(cell)) for cell in cells)


def _has_spaces_in_amounts(lines: Sequence[Sequence[Word]]) -> bool:
    """Whether large amounts are written with spaces here, and not with commas or nothing at all."""
    pairs = [pair for line in lines for pair in pairwise(line)]
    split = sum(_is_a_space_away(before, word) and _splits_an_amount(before.text, word.text) for before, word in pairs)
    whole = sum(bool(_LARGE.fullmatch(text)) and not YEAR.fullmatch(text) for text in {word.text for pair in pairs for word in pair})

    def lines_alike(spaces_in_amounts: bool) -> int:
        """How many lines have the same number of amounts. In "148 131", columns that stand close together make one of two."""
        amounts = (sum(is_amount(cell.text) for cell in _cells(line, spaces_in_amounts)) for line in lines)
        return max(Counter(filter(None, amounts)).values(), default=0)

    return split > whole and lines_alike(True) >= lines_alike(False)


def lines_of(page: int, blocks: Sequence[Mapping[str, Any]], words: Iterable[Sequence[Any]]) -> List[Line]:
    """The lines of a page from its blocks and words as PyMuPDF gives them."""
    lines = _in_lines(piece for word in _upright(blocks, words) for piece in _without_leaders(word))
    spaces_in_amounts = _has_spaces_in_amounts(lines)
    return [Line(page, _cells(line, spaces_in_amounts)) for line in lines if line]
