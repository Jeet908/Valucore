"""
lines.py - What a line of accounts is called, and adding lines up without counting a total and its parts twice.
"""
from __future__ import annotations

import re
from functools import lru_cache
from typing import Collection, List, Optional, Sequence, Tuple

Series = List[Optional[float]]
Line = Tuple[str, Series]  # the name of a line in small letters, and its amount in each year

_MARKER = re.compile(r"^\W*(?:(?:\d{1,2}|[ivx]{1,5}|[a-z])\s*[.):\]-]\s*)*")  # "1. ", "(a) ", "- "
_ONLY_A_MARK = re.compile(r"\W*(?:(?:\d{1,2}|[ivx]{1,5}|[a-z])\W+)*(?:[ivx]{1,5}|[a-z])\W*", re.IGNORECASE)
_ASIDE = re.compile(r"\W*\b(?:excl\w*|incl\w*|other than|net of)\b.*$")  # "Liabilities (excluding debt)"
# A rate, a ratio or a count is not an amount, whatever line it is named after: "EBITDA margin", "Receivable days".
_MEASURE = re.compile(
    r"\bgrowth\b|\bratios?\b|\bpercent\w*|(?:^|[^\d\s])\s*%|\b(?:yoy|cagr|dso|dpo|dio)\b|\b(?:multiple|times)\b"
    r"|\bper (?:share|unit|employee|user|customer|head|day|month|store|tonne?|kg)\b"
    r"|\b(?:profit|operating|net|ebitda?|pbt|pat) margins?\b|(?:^|[^\d\s-])\s*\bdays\b|\breturn on\b|\bcover(?:age)?\b|\bweights?\b"
    r"|\b(?:tax|interest|discount) rate\b|\b(?:debt|borrowings?)\s*(?:/|-|to)\s*(?:equity|ebitda|assets?|capital)\b")

_LONGEST_RUN = 30  # no line of accounts is the total of more lines than this
_ROUNDING = 0.002


@lru_cache(maxsize=4096)
def plain_name(label: str) -> str:
    """The name in small letters, without its number and what is said beside it: "1. Sales (net of GST)" is "sales"."""
    name = _MARKER.sub("", label.lower().replace("_", " "), count=1).strip()
    return _ASIDE.sub("", name) or name


def is_mark(text: str) -> bool:
    """Whether a text only numbers a line: "(a)", "II." or "1 (b)"."""
    return bool(_ONLY_A_MARK.fullmatch(text))


@lru_cache(maxsize=4096)
def is_measure(label: str) -> bool:
    """Whether a line with this name gives a rate, a ratio or a count, and not an amount."""
    return bool(_MEASURE.search(label.lower()))


def add_rows(rows: Sequence[Series], width: int) -> Series:
    """Year totals; a year none of the rows reports stays None."""
    return [sum(v for v in year if v is not None) if any(v is not None for v in year) else None
            for year in (zip(*rows) if rows else [()] * width)]


def adds_up(total: Series, parts: Series) -> bool:
    """Whether the parts give the total in every year, apart from rounding."""
    def close(whole: Optional[float], added: Optional[float]) -> bool:
        if whole is None or added is None:
            return whole is added
        step = 1.0 if whole == int(whole) and added == int(added) else 0.01
        return abs(whole - added) <= max(step, _ROUNDING * abs(whole))

    return any(total) and all(map(close, total, parts))


def is_given_above(amounts: Series, above: Sequence[Series]) -> bool:
    """Whether a line above gives the same amounts in several years. In a single year two amounts may be the same by chance."""
    return sum(bool(amount) for amount in amounts) > 1 and amounts in above


def _parts_beside(place: int, rows: Sequence[Line], lines: Collection[int]) -> range:
    """The lines directly below or above this one that add up to it. Empty when none do."""
    total = rows[place][1]
    years = sum(amount is not None for amount in total)
    for step in (1, -1):
        for count in range(2, _LONGEST_RUN + 1):
            last = place + step * count
            if not 0 <= last < len(rows):
                break
            run = range(place + 1, last + 1) if step > 0 else range(last, place)
            # In a single year unrelated amounts may add up by chance.
            if (years > 1 or all(at in lines for at in run)) and adds_up(total, add_rows([rows[at][1] for at in run], 0)):
                return run
    return range(0)


def without_parts(lines: Sequence[int], rows: Sequence[Line]) -> List[int]:
    """Those of these lines that neither repeat another one nor are already in the total that another one gives."""
    first = [place for at, place in enumerate(lines) if rows[place] not in [rows[before] for before in lines[:at]]]
    counted = {part for place in first for part in _parts_beside(place, rows, first)}
    return [place for place in first if place not in counted]
