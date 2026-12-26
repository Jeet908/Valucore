"""
charges.py - The depreciation, the interest and the other income of the year, where the accounts give them on several lines: "Finance costs" and "Interest on lease liabilities".

A further line may give more, or it may list a part of the first one again. The profit shows which it is.
"""
from __future__ import annotations

import re
from itertools import takewhile
from typing import Callable, Iterable, List, Mapping, NamedTuple, Optional, Sequence, Tuple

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
_ALL_INTEREST = re.compile(r"(?:total |net )*(?:financ\w+ (?:costs?|charges?|expenses?)|borrowing costs?|interest(?: (?:expenses?|costs?|charges?|paid))?)(?:\W+net\W*)?")
# "Net finance costs" may be smaller than a line of interest that is part of them, and so may "Other income (expense)".
_MAY_BE_NET = re.compile(r"\bnet\b|\bincome\b.*\b(?:loss|expense)")


class Reading(NamedTuple):
    """What a file may mean by its lines of one kind, such as those of interest."""

    readings: List[Series]
    likely: Series  # the reading to take where the profit does not show which one is right


def _names_more_wear(label: str) -> bool:
    return set(re.findall(r"[a-z]+", _IN_BRACKETS.sub("", plain_name(label)))) <= _WORDS


def _names_all_wear(label: str) -> bool:
    return len({word[:5] for word in _WEAR.findall(label)}) > 1


def _holds(line: Line, others: Series) -> bool:
    """Whether a line for the whole may hold the others. A total is not smaller than its parts in any year, unless they are of opposite signs."""
    label, amounts = line
    years = [(whole or 0, part or 0) for whole, part in zip(amounts, others)]
    return bool(_MAY_BE_NET.search(label)) or all(whole * part < 0 or abs(part) <= abs(whole) or adds_up([whole], [part]) for whole, part in years)


def reading_of(run: List[Line], is_one_more: Callable[[str], bool], names_all: Callable[[str], bool], may_repeat: Callable[[str], bool] = lambda label: True) -> Reading:
    """The first line alone, a line for the whole, or the first line and those that give more, without one that repeats another or is their total."""
    counted = [place for place, (label, _) in enumerate(run) if place == 0 or is_one_more(label)]
    given_once = [place for place in counted if not (may_repeat(run[place][0]) and is_given_above(run[place][1], [run[above][1] for above in counted if above < place]))]
    added = without_parts(given_once, run)
    together, others = (add_rows([run[place][1] for place in places], 0) for places in (added, [place for place in added if place > 0]))
    (first, alone), whole = run[0], [line for line in run if names_all(line[0])]
    total = next((amounts for label, amounts in whole if plain_name(label).startswith("total")), None)
    return Reading([alone, *(amounts for _, amounts in whole), together], total or (alone if names_all(first) and _holds(run[0], others) else together))


def depreciation_given(rows: List[Line], first: int) -> Reading:
    """The depreciation of this line and of those directly below it."""
    return reading_of([rows[first], *takewhile(lambda line: _WEAR.search(line[0]), rows[first + 1:])], _names_more_wear, _names_all_wear)


def interest_given(costs: List[Line], names_interest: Callable[[str], bool]) -> Reading:
    """The interest among these costs, the first of which is interest."""
    return reading_of([line for line in costs if _FINANCING.search(line[0])], lambda label: names_interest(label) and not _NOT_ONE_MORE.search(label),
                      lambda label: bool(_ALL_INTEREST.fullmatch(plain_name(label))))


def _leaves(earned: Series, charges: Sequence[Series], profit: Series) -> bool:
    """Whether these earnings less the charges give the profit. The charges may be given with or without a minus."""
    return adds_up(earned, add_rows([profit, *([None if amount is None else abs(amount) for amount in charge] for charge in charges)], 0))


def _only_one(readings: Iterable[Series]) -> Optional[Series]:
    found = list(readings)
    return found[0] if found and all(reading == found[0] for reading in found) else None


def _in_the_totals(more: Reading, sales: Series, totals: Sequence[Series]) -> Optional[Series]:
    """The other income that a line such as "Total income" gives together with the sales."""
    beside = [add_rows([total, [None if amount is None else -amount for amount in sales]], 0) for total in totals]
    return _only_one(reading for reading in more.readings if any(adds_up(reading, rest) for rest in beside))


def as_the_profit_shows(wear: Reading, interest: Reading, more: Reading, results: Mapping[str, Series], costs: Sequence[Series], totals: Sequence[Series]) -> Tuple[Series, Series, Series]:
    """The depreciation, the interest and the other income that lead from the sales less the costs, from the EBITDA or from the EBIT to the profit before tax."""
    sales, ebitda, ebit, profit = (results[field] for field in ("revenue", "ebitda", "ebit", "pbt"))
    in_totals = _in_the_totals(more, sales, totals)
    ways = [(worn, paid, beside) for worn in wear.readings for paid in interest.readings for beside in ([in_totals] if in_totals else more.readings)]

    def leading(earned: Series, charged: slice, holds_other_income: bool) -> List[Tuple[Series, Series, Series]]:
        """The ways that lead from these earnings to the profit. None when the file does not give them."""
        if not any(earned):
            return []
        return [way for way in ways if _leaves(earned if holds_other_income else add_rows([earned, way[2]], 0), way[charged], profit)]

    left = add_rows([sales, *([None if amount is None else -abs(amount) for amount in cost] for cost in costs)], 0)
    from_costs = leading(left, slice(2), False) or leading(left, slice(2), True)
    from_ebitda, from_ebit = ([way for held in (False, True) for way in leading(earned, charged, held)] for earned, charged in ((ebitda, slice(2)), (ebit, slice(1, 2))))
    before_wear = (from_costs, from_ebitda)
    worn = _only_one([*(way[0] for found in before_wear for way in found), *(worn for worn in wear.readings if _leaves(ebitda, (worn,), ebit))])
    paid = _only_one(way[1] for found in (*before_wear, from_ebit) for way in found)
    beside = next(filter(None, (_only_one(way[2] for way in found) for found in (*before_wear, from_ebit))), None)
    return worn or wear.likely, paid or interest.likely, in_totals or beside or more.likely
