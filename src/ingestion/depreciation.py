"""
depreciation.py - The depreciation of the year, where the accounts give it on several lines: "Depreciation" and "Depreciation on right-of-use assets".
"""
from __future__ import annotations

import re
from itertools import takewhile
from typing import List, Mapping

from src.ingestion.lines import Line, Series, add_rows, adds_up, is_given_above, plain_name, without_parts

_CHARGE = re.compile(r"\b(?:depreciation|amorti[sz]ation)\b")
# A line with any other word is not one more charge: "Of which on leased assets", "Amortisation of loan fees".
_WORDS = frozenset("depreciation amortisation amortization d a and of on for the less add total expense expenses charge charges year asset assets property plant "
                   "equipment ppe tangible fixed owned buildings machinery vehicles furniture fixtures computers intangible intangibles other acquired software patents "
                   "trademarks licences licenses goodwill right to use rou lease leased finance".split())
_IN_BRACKETS = re.compile(r"\([^)]*\)")


def _names_a_charge(label: str) -> bool:
    return set(re.findall(r"[a-z]+", _IN_BRACKETS.sub("", plain_name(label)))) <= _WORDS


def _added_up(run: List[Line]) -> Series:
    """The first line and those that give more depreciation, without one that repeats another or that is their total."""
    charges = [place for place, (label, _) in enumerate(run) if place == 0 or _names_a_charge(label)]
    given_once = [place for place in charges if not is_given_above(run[place][1], [run[above][1] for above in charges if above < place])]
    return add_rows([run[place][1] for place in without_parts(given_once, run)], 0)


def _leads_to_the_profit(charge: Series, results: Mapping[str, Series]) -> bool:
    """Whether the EBITDA less this depreciation gives the EBIT, or the profit before tax once the interest is taken off as well."""
    worn, financed = ([None if amount is None else abs(amount) for amount in costs] for costs in (charge, results["interest"]))
    return any(adds_up(results["ebitda"], add_rows(parts, 0)) for parts in ([worn, results["ebit"]], [worn, financed, results["pbt"]]))


def charge_for_the_year(rows: List[Line], first: int, results: Mapping[str, Series]) -> Series:
    """The amounts of this line, with those of the lines directly below it that give more depreciation.

    Such a line may also list a part again. The profit shows which it is. If it does not, a line that names both depreciation and amortisation is the total."""
    label, alone = rows[first]
    together = _added_up([rows[first], *takewhile(lambda line: _CHARGE.search(line[0]), rows[first + 1:])])
    right = [charge for charge in (alone, together) if _leads_to_the_profit(charge, results)]
    if len(right) == 1:
        return right[0]
    return alone if len({word[:5] for word in _CHARGE.findall(label)}) > 1 else together
