"""
original_cost.py - Equipment, intangibles and leased assets at their net figure, where a file also gives their original cost and the depreciation so far.

"Equipment 500, less accumulated depreciation 300, net 200" is one asset of 200. The net figure is taken as stated, or worked out when it is missing.
"""
from __future__ import annotations

import re
from itertools import groupby
from typing import List, NamedTuple, Optional

from src.ingestion.leased import names_leased_assets
from src.ingestion.lines import Line, Series, add_rows, adds_up, plain_name

_COST, _WEAR, _NET = "cost", "wear", "net"
_EQUIPMENT, _RIGHTS, _LEASED = "property, plant and equipment", "intangible assets", "right-of-use assets"

_SO_FAR = r"\b(?:acc(?:um(?:ulated)?)?|cumulative|(?:provision|reserve|allowance) for)\b"
_WORN = r"\b(?:depreciation|depr?n|amorti[sz]ation|depletion|impairment)\b"
_NAMES_WEAR = re.compile(rf"(?:less\b\W*)?(?:{_SO_FAR}.*)?{_WORN}")
_UP_TO_NOW = re.compile(rf"{_SO_FAR}|\bto date\b|\bless\b.*\bimpairment\b")  # and not only in the year
_TAKEN_OFF = re.compile(rf"\W*\b(?:net of|less|after(?: deducting)?)\W+{_SO_FAR}.*{_WORN}.*$")

_WHOLE = re.compile(r"\bproperty\b.*\bequipment\b|\bproperty,? plant\b|\bppe\b|\bpp&e\b|\bfixed assets?\b|\btangible\b|\b(?:net|gross) block\b")
_PART = re.compile(r"\b(?:property|plant|equipments?|machinery|land|buildings?|furniture|fixtures|fittings|vehicles?|computers?|leasehold improvements?)\b")
_INTANGIBLE = re.compile(r"\bintangibles?\b")
_NOT_OWNED = re.compile(
    r"goodwill|\bunder (?:development|construction)\b|\bprogress\b|\bliabilit|\btax|\bexpen|\brepairs?\b|\bmaintenance\b|\brent|\bhire\b|\binsurance\b|\bloans?\b|payable|\bcosts? of\b"
    r"|\b(?:purchases?|additions?|acquisitions?|proceeds|sales?|disposals?|investments?|advances?|deposits?|income|gain|loss|turnover|held for sale)\b"
    r"|\bright\W{1,3}of\W{1,3}use\b|\bother (?:(?:non-?)?current )?assets?\b")
_ORIGINAL = re.compile(r"\bgross\b|\bcost\b")
_LEFT = re.compile(r"\bnet\b|\bless\b|\bafter\b|\bwritten.down\b|\bwdv\b|(?<!gross )\b(?:book value|carrying)\b")
# The name of a sum that does not say of what.
_JUST_A_SUM = re.compile(r"(?:(?:sub\W?)?total|net|gross|cost|wdv|(?:total |net |gross )?(?:book value|carrying (?:amount|value)|cost|amount|value)|written.down value)\W*")


class _Entry(NamedTuple):
    label: str
    amounts: Series
    kind: str


def _add(entries: List[_Entry]) -> Series:
    """What these lines come to in each year. The depreciation so far lowers it, with or without a minus in the file."""
    return add_rows([[-abs(amount) if amount and entry.kind == _WEAR else amount for amount in entry.amounts] for entry in entries], 0)


def names_wear(label: str) -> bool:
    return bool(_NAMES_WEAR.match(plain_name(label)))


def without_what_was_taken_off(label: str) -> str:
    """The name of a net figure alone: "Equipment, net of accumulated depreciation of $68" is "equipment"."""
    return label if names_wear(label) else _TAKEN_OFF.sub("", label.lower()) or label


def _is_just_a_sum(label: str) -> bool:
    return bool(_JUST_A_SUM.fullmatch(plain_name(label)))


def _is_of_intangibles(label: str) -> bool:
    """Whether this depreciation is that of intangibles alone."""
    return bool(_INTANGIBLE.search(label)) or ("amorti" in label and "depreciation" not in label)


def _asset_of(label: str) -> str:
    """Which of the three assets a line is about."""
    if names_leased_assets(without_what_was_taken_off(label)):
        return _LEASED
    return _RIGHTS if _INTANGIBLE.search(label) else _EQUIPMENT


def _is_original_cost(label: str) -> bool:
    return bool(_ORIGINAL.search(label.lower())) and not _LEFT.search(label.lower())


def _kind_of(label: str) -> Optional[str]:
    """What a line says of equipment, intangibles or leased assets. None when it is about something else."""
    if names_wear(label):
        return _WEAR
    name = without_what_was_taken_off(label).lower()
    if not names_leased_assets(name) and (_NOT_OWNED.search(name) or not any(names.search(name) for names in (_WHOLE, _PART, _INTANGIBLE))):
        return None
    return _NET if _LEFT.search(label.lower()) else _COST


def _name_for(entries: List[_Entry]) -> str:
    """A name for the sum of these lines."""
    found = [entry.label for entry in entries if entry.kind != _WEAR]
    if not found:
        return entries[0].label
    assets = {_asset_of(label) for label in found}
    if _EQUIPMENT not in assets:
        return min(assets)
    return _EQUIPMENT if any(_WHOLE.search(label) for label in found) else "equipment"


def _with_sum(left: List[_Entry], label: str, amounts: Series) -> Optional[List[_Entry]]:
    """The lines so far, with this one in the place of those it is the sum of. None when it is not a sum of the last ones."""
    size = next((size for size in range(1, len(left) + 1) if adds_up(amounts, _add(left[-size:]))), 0)
    added = left[len(left) - size:]
    if not added and _LEFT.search(label):  # more was taken off than the lines above say
        same = [entry.kind != _NET and (entry.kind == _WEAR or _is_same_kind(entry.label, label)) for entry in left]
        added = left[len(left) - next((at for at, fits in enumerate(reversed(same)) if not fits), len(same)):]
        added = added if {entry.kind for entry in added} == {_COST, _WEAR} else []
    if not added:
        return None
    kinds = {entry.kind for entry in added}
    kind = _WEAR if kinds == {_WEAR} else _COST if kinds in ({_COST}, {_COST, _NET}) else _NET
    return [*left[:len(left) - len(added)], _Entry(_name_for(added) if _is_just_a_sum(label) else label, amounts, kind)]


def _is_same_kind(label: str, other: str) -> bool:
    return _is_just_a_sum(other) or _asset_of(label) == _asset_of(other)


def _worked_out(entries: List[_Entry]) -> Optional[List[_Entry]]:
    """What is left of the cost where no line says it. None when these lines do not give it."""
    costs, worn = ([entry for entry in entries if entry.kind == kind] for kind in (_COST, _WEAR))
    if not costs or not worn:
        return entries
    if not (all(_UP_TO_NOW.search(entry.label) for entry in worn) or _is_original_cost(costs[-1].label)):
        return None  # "Depreciation" may be the charge for the year
    if any(_is_of_intangibles(entry.label) for entry in worn) and all(_asset_of(entry.label) == _EQUIPMENT for entry in costs):
        return None
    left = [None if cost is None else cost + (taken or 0.0) for cost, taken in zip(_add(costs), _add(worn))]
    return None if any((amount or 0) < 0 for amount in left) else [_Entry(_name_for(costs), left, _NET)]


def _net_lines(block: List[Line]) -> List[Line]:
    """The lines of one block of such assets, with the net figures alone. The same lines when they do not give them."""
    if not any(names_wear(label) for label, _ in block):
        return block
    left: List[_Entry] = []
    for place, (label, amounts) in enumerate(block):
        kind = _kind_of(label)
        may_be_a_sum = kind != _WEAR and (kind is None or _WHOLE.search(label) or re.search(r"\b(?:net|total)\b", label))
        summed = _with_sum(left, label, amounts) if may_be_a_sum else None
        if summed is None and kind is None:  # the total of something else
            return [*_net_lines(block[:place]), block[place], *_net_lines(block[place + 1:])]
        left = summed or [*left, _Entry(label, amounts, kind or _COST)]
    parts = [_worked_out(list(run)) if not is_net else list(run) for is_net, run in groupby(left, lambda entry: entry.kind == _NET)]
    if any(part is None for part in parts):
        return block
    return _as_lines([entry for part in parts for entry in part or []])


def _as_lines(entries: List[_Entry]) -> List[Line]:
    """The entries as lines. Kinds of equipment, such as vehicles and machinery, are added up where no line gives them all."""
    owned = [entry for entry in entries if entry.kind != _WEAR]
    kinds = [entry for entry in owned if not _WHOLE.search(entry.label) and _asset_of(entry.label) == _EQUIPMENT]
    if not kinds or any(_WHOLE.search(entry.label) for entry in owned):
        return [(entry.label, entry.amounts) for entry in entries]
    return [(_EQUIPMENT, _add(kinds)), *((entry.label, entry.amounts) for entry in entries if entry not in kinds)]


def at_net_figures(rows: List[Line]) -> List[Line]:
    """The lines, with equipment, intangibles and leased assets at their net figure wherever the depreciation so far is given as well."""
    done: List[Line] = []
    block: List[Line] = []
    for line in [*rows, ("", [])]:
        kind = _kind_of(line[0])
        if kind in (_COST, _NET) or (block and (kind == _WEAR or _is_just_a_sum(line[0]))):
            block = [*block, line]
            continue
        done = [*done, *_net_lines(block), line]
        block = []
    return _without_repeated_costs(done[:-1])


def _without_repeated_costs(rows: List[Line]) -> List[Line]:
    """The lines, without an original cost where another line gives the net figure."""
    named = [(label, _asset_of(label)) for label, _ in rows if _kind_of(label) in (_COST, _NET) and (_WHOLE.search(label) or _asset_of(label) != _EQUIPMENT)]
    given = {asset for label, asset in named if not _is_original_cost(label)}
    repeated = {label for label, asset in named if _is_original_cost(label) and asset in given}
    return [line for line in rows if line[0] not in repeated]
