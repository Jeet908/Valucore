"""
Which year a column of accounts belongs to.

Reports name their forecast years after the last reported one, and files list their years in either direction.
Both are read from the headings of the accounts. A year that a heading does not name is never guessed.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any, Dict, List, Optional, Sequence

_MONTH = (r"\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|"
          r"oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
# Two years in a row, as in 2024-25 or FY24/25, but not the start or end of a date such as 31-03-2025.
_PAIR = re.compile(r"(?<![\d/.-])(\d{4}|\d{2})\s*[-/\u2013\u2014]\s*(\d{4}|\d{2})(?![\d/.-])")
_FULL = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")
_MARKED = re.compile(r"(?:\b[fc]\.?\s?y\.?|['\u2019])[\s'\u2019/_-]*(\d{2})(?!\d)", re.IGNORECASE)  # FY25, F.Y. 25, Mar'25
_DATED = re.compile(rf"(?:{_MONTH}|\b\d{{1,2}}[/.-]\d{{1,2}}(?=[/.-]))[\s./_-]*(\d{{2}})(?!\d)", re.IGNORECASE)  # Mar-25, 31/03/25

# "Current Year", "Figures for the previous reporting period", "C.Y.", or just "Current".
_THIS_YEAR = re.compile(r"\b(?:current|this|latest)\s+(?:\w+\s+)?(?:year|period)\b|\bc\.?\s?y\b|^\W*current\W*$", re.IGNORECASE)
_YEAR_BEFORE = re.compile(r"\b(?:previous|prior|preceding|last)\s+(?:\w+\s+)?(?:year|period)\b|\bp\.?\s?y\b|^\W*(?:previous|prior)\W*$",
                          re.IGNORECASE)


# "FY26E", "2026 (F)", "Budget 2026". A P alone may stand for provisional, so it says nothing.
_FORECAST = re.compile(r"\d\s*\(?[EFB]\)?(?![A-Z0-9])|\b(?:forecast|project(?:ed|ion)|estimate|budget|(?:est|proj|plan(?:ned)?)\b)", re.IGNORECASE)
# "Q1 FY25", "1QFY25", "H1 FY25", "9M FY25", "Quarter ended 30 June 2024", "Nine months ended…"
_PART_OF_A_YEAR = re.compile(r"\bq[1-4](?!\d)|\b[1-4]q|\bh[12](?!\d)|\b[369]\s?m(?=\b|fy)|\b(?:[369]|three|six|nine)\s+months?\b"
                             r"|\bquarter|\bhalf[\s-]?year|\bmonth(?:ly|\s+ended)\b", re.IGNORECASE)
_DAY_OF_A_MONTH = re.compile(rf"{_MONTH}\.?\s\d{{1,2}}$", re.IGNORECASE)
_BEGINS_WITH_A_YEAR = re.compile(r"\s*(?:19|20)\d{2}(?!\d)")
_YEAR_FIRST = re.compile(r"(?<!\d)\d{4}[-/.](\d{1,2})[-/.]\d{1,2}(?!\d)")  # 2025-03-31
_YEAR_LAST = re.compile(r"(?<![\d.])(\d{1,2})[-/.](\d{1,2})[-/.](?:\d{4}|\d{2})(?!\d)")  # 31.03.2025 or 03/31/2025


def _full_year(two_digits: int) -> int:
    return two_digits + (2000 if two_digits < 70 else 1900)


def _pair_end(first: str, second: str) -> Optional[int]:
    """The second of two years in a row, or None if they are not."""
    start = int(first) if len(first) == 4 else _full_year(int(first))
    follows = int(second) == (start + 1 if len(second) == 4 else (start + 1) % 100)
    return start + 1 if follows else None


def year_end(heading: str) -> Optional[int]:
    """The calendar year in which the accounts under this heading end, or None if it does not say."""
    pairs = [end for first, second in _PAIR.findall(heading) if (end := _pair_end(first, second))]
    if pairs:
        return max(pairs)
    if full := _FULL.findall(heading):
        return max(map(int, full))
    if marked := _MARKED.search(heading):
        return _full_year(int(marked[1]))
    if dated := _DATED.search(heading):
        year = _full_year(int(dated[1]))
        return year if year <= date.today().year + 1 else None  # "March 31" is a day, not the year 2031
    return None


def _month(heading: str) -> Optional[str]:
    """The last month a heading names, as "01" to "12", or None if it names none."""
    if named := re.findall(_MONTH, heading, re.IGNORECASE):
        return f"{'jan feb mar apr may jun jul aug sep oct nov dec'.split().index(named[-1][:3].lower()) + 1:02}"
    if year_first := _YEAR_FIRST.findall(heading):
        return year_first[-1].zfill(2)
    if year_last := _YEAR_LAST.findall(heading):
        day, month = year_last[-1]
        return (month if int(month) <= 12 else day).zfill(2)
    return None


def same_year(heading: str, other: str) -> bool:
    """Whether two headings are for the same year, by its number or by words. "31 March 2025" and "30 September 2025" are not."""
    year, months = year_end(heading), {_month(heading), _month(other)} - {None}
    if year is None:
        by_words = year_end(other) is None and names_this_or_last_year(heading) and names_this_or_last_year(other)
        return by_words and bool(_THIS_YEAR.search(heading)) == bool(_THIS_YEAR.search(other))
    return year == year_end(other) and len(months) < 2


def continues_a_date(text: str, following: str) -> bool:
    """Whether a date was split at its comma: into "December 31" and " 2024"."""
    return bool(_DAY_OF_A_MONTH.search(text) and _BEGINS_WITH_A_YEAR.match(following))


def names_a_forecast(heading: str) -> bool:
    """Whether a heading marks its year as a forecast, an estimate or a budget."""
    return bool(_FORECAST.search(heading))


def names_part_of_a_year(heading: str) -> bool:
    """Whether a heading is for a quarter, a half year or some months."""
    return bool(_PART_OF_A_YEAR.search(heading))


def forecast_labels(last_reported: str, count: int) -> List[str]:
    """Headings of the forecast years: FY26E, FY27E… or, when the last reported year is not named, Year +1E, Year +2E…"""
    last = year_end(last_reported)
    if last is None:
        return [f"Year +{ahead}E" for ahead in range(1, count + 1)]
    return [f"FY{(last + ahead) % 100:02d}E" for ahead in range(1, count + 1)]


def names_this_or_last_year(heading: str) -> bool:
    """Whether the heading places its year only by words such as "current" or "previous"."""
    return bool(_THIS_YEAR.search(heading) or _YEAR_BEFORE.search(heading))


def _places(headings: Sequence[str]) -> List[Optional[int]]:
    years = [year_end(heading) for heading in headings]
    if None not in years:
        return years
    return [int(bool(_THIS_YEAR.search(heading))) if names_this_or_last_year(heading) else None for heading in headings]


def time_order(headings: Sequence[str]) -> List[int]:
    """Positions of the headings from the oldest year to the latest, or as they stand when they do not say."""
    as_they_stand = list(range(len(headings)))
    places = _places(headings)
    if None in places or not places:
        return as_they_stand
    if len(set(places)) == len(places):
        return sorted(as_they_stand, key=places.__getitem__)
    latest_first = places[0] > places[-1] and all(a >= b for a, b in zip(places, places[1:]))
    return as_they_stand[::-1] if latest_first else as_they_stand


def in_time_order(accounts: Dict[str, Any]) -> Dict[str, Any]:
    """The accounts with their `periods`, and every line that has one figure for each, from the oldest to the latest."""
    order = time_order([str(heading) for heading in accounts.get("periods") or []])

    def arranged(line: Any) -> Any:
        return [line[i] for i in order] if order and isinstance(line, list) and len(line) == len(order) else line

    return {name: arranged(line) for name, line in accounts.items()}


def year_notes(headings: Sequence[str]) -> List[str]:
    """What a reader must know when the last of the headings, given in time order, does not name its year."""
    if headings and year_end(headings[-1]) is not None:
        return []
    if headings and names_this_or_last_year(headings[-1]):
        return ["The file does not name its years, so the forecast years are counted from the current one."]
    return ["The file does not name its years. The last one is taken as the latest, "
            "and the forecast years are counted from it."]
