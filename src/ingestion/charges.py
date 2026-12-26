"""
charges.py - The depreciation and the interest of the year, where the accounts give them on several lines: "Finance costs" and "Interest on lease liabilities".

A further line may be one more charge, or it may list a part of the first one again. The profit shows which it is.
"""
from __future__ import annotations

import re
from itertools import takewhile
from typing import Callable, List, Mapping, NamedTuple, Optional, Sequence, Tuple

from src.ingestion.lines import Line, Series, add_rows, adds_up, is_given_above, plain_name, without_parts

_WEAR = re.compile(r"\b(?:depreciation|amorti[sz]ation)\b")
# A line with any other word is not one more charge: "Of which on leased assets", "Amortisation of loan fees".
_WORDS = frozenset("depreciation amortisation amortization d a and of on for the less add total expense expenses charge charges year asset assets property plant "
                   "equipment ppe tangible fixed owned buildings machinery vehicles furniture fixtures computers intangible intangibles other acquired software patents "
                   "trademarks licences licenses goodwill right to use rou lease leased finance".split())
_IN_BRACKETS = re.compile(r"\([^)]*\)")
_FINANCING = re.compile(r"\binterest\b|\bfinanc|\bborrowing|\bbank charges?\b")
_NOT_ONE_MORE = re.compile(r"\bnet\b|\bwhich\b|\bthereof\b|\bincl|\bcapitali[sz]ed\b")
# "Finance costs" may be all the interest. "Interest on bank loans" is that of the loans alone.
_ALL_INTEREST = re.compile(r"(?:total |net )*(?:financ\w+ (?:costs?|charges?|expenses?)|borrowing costs?|interest(?: (?:expenses?|costs?|charges?|paid))?)(?:\W+net)?")


class Charge(NamedTuple):
    """What a file may mean by its lines of one charge."""

    readings: List[Series]
    likely: Series  # the reading to take where the profit does not show which one is right


def _names_more_wear(label: str) -> bool:
    return set(re.findall(r"[a-z]+", _IN_BRACKETS.sub("", plain_name(label)))) <= _WORDS


def _names_all_wear(label: str) -> bool:
    return len({word[:5] for word in _WEAR.findall(label)}) > 1


def _charge(run: List[Line], is_one_more: Callable[[str], bool], names_all: Callable[[str], bool]) -> Charge:
    """The first line alone, a line for the whole charge, or the first line and those that give more, without one that repeats another or is their total."""
    counted = [place for place, (label, _) in enumerate(run) if place == 0 or is_one_more(label)]
    given_once = [place for place in counted if not is_given_above(run[place][1], [run[above][1] for above in counted if above < place])]
    together = add_rows([run[place][1] for place in without_parts(given_once, run)], 0)
    (first, alone), whole = run[0], [line for line in run if names_all(line[0])]
    total = next((amounts for label, amounts in whole if plain_name(label).startswith("total")), None)
    return Charge([alone, *(amounts for _, amounts in whole), together], total or (alone if names_all(first) else together))


def depreciation_given(rows: List[Line], first: int) -> Charge:
    """The depreciation of this line and of those directly below it."""
    return _charge([rows[first], *takewhile(lambda line: _WEAR.search(line[0]), rows[first + 1:])], _names_more_wear, _names_all_wear)


def interest_given(costs: List[Line], names_interest: Callable[[str], bool]) -> Charge:
    """The interest among these costs, the first of which is interest."""
    return _charge([line for line in costs if _FINANCING.search(line[0])], lambda label: names_interest(label) and not _NOT_ONE_MORE.search(label),
                   lambda label: bool(_ALL_INTEREST.fullmatch(plain_name(label))))


def _leaves(earned: Series, charges: Sequence[Series], profit: Series) -> bool:
    """Whether these earnings less the charges give the profit. The charges may be given with or without a minus."""
    return adds_up(earned, add_rows([profit, *([None if amount is None else abs(amount) for amount in charge] for charge in charges)], 0))


def _only_one(readings: List[Series]) -> Optional[Series]:
    return readings[0] if readings and all(reading == readings[0] for reading in readings) else None


def as_the_profit_shows(wear: Charge, interest: Charge, results: Mapping[str, Series], worked_out: Series) -> Tuple[Series, Series]:
    """The depreciation and the interest that lead from the EBITDA, as stated or worked out from the costs, to the EBIT and the profit before tax."""
    ebitda, ebit, profit = (results[field] for field in ("ebitda", "ebit", "pbt"))
    pairs = [(worn, paid) for worn in wear.readings for paid in interest.readings if any(_leaves(earned, (worn, paid), profit) for earned in (ebitda, worked_out))]
    worn = _only_one([*(worn for worn, _ in pairs), *(worn for worn in wear.readings if _leaves(ebitda, (worn,), ebit))])
    paid = _only_one([*(paid for _, paid in pairs), *(paid for paid in interest.readings if _leaves(ebit, (paid,), profit))])
    return worn or wear.likely, paid or interest.likely
