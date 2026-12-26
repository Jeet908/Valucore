"""
other_income.py - Which lines give income beside the sales: interest, dividends and rent the company receives, gains on what it sells beside its goods, amounts written back.
"""
from __future__ import annotations

import re
from functools import lru_cache
from typing import List

from src.ingestion.charges import Reading, reading_of
from src.ingestion.lines import Line, plain_name

_ALL = re.compile(r"(?:total |net )*(?:other(?: non-?operating)?|non-?operating|(?:other )?indirect) incomes?(?:\W+(?:net|and|or|expenses?|loss(?:es)?|refer|see|notes?|no|\d+))*\W*")
_EARNED = re.compile(
    r"\b(?:other|non-?operating|indirect|misc\w*\.?|sundry|finance|financial|investment|treasury) incomes?\b|\b(?:misc\w*\.?|sundry) receipts?\b"
    r"|\bincome from (?:investments?|mutual funds?|deposits?|dividends?|interest|rent\w*|house property|other sources)\b"
    r"|\binterest (?:income|received|earned|from)\b|\binterest\b[^()]*\bearned\b|\binterest (?:and|&) dividends?\b"
    r"|\binterest\b.*(?:\b(?:fixed|bank|term) deposits?\b(?! (?:from|of|taken|accepted))|\bdeposits? with\b|\bfdr?s?\b|\bsavings?\b|\binvestments?\b|\brefund\b|\bloans? (?:given|to)\b)"
    r"|\bdividends? (?:income|received|earned|from)\b|\b(?:rent|rental|lease) (?:income|received|receipts?)\b")
# "Operating profit with other income" is a profit, and "Interest cost on investment loan" a cost.
_NOT_EARNED = re.compile(r"\b(?:profits?|earnings|ebitda?|revenues?|sales)\b|\binterest (?:expenses?|costs?|charges?)\b")
# "Profit/(loss)" is a gain and "(Profit)/loss" is a loss: what stands in brackets is given with a minus.
_GAIN = re.compile(
    r"\b(?:profits?|gains?|surplus)(?!\))(?:\W+loss(?:es)?\b\)?)? (?:on|from)\b.*\b(?:sale of|disposals?|redemption|termination|investments?|fair value|exchange|currenc\w+)\b"
    r"|\b(?:exchange|forex|fair value)\b.*\bgains?\b(?!\))|\b(?:liabilit\w+|provisions?|balances|creditors?|debts?)\b.*\bwritten[- ]back\b")
_NOT_A_GAIN = re.compile(r"^(?:net )?loss(?:es)?\b(?!\))|\bgross\b")
_NEITHER = re.compile(r"\b(?:before|after|comprehensive|receivables?|payable|paid|accrued|outstanding|unearned|deferred|advance|reserves?)\b|\btax(?:es)? on\b|\bfor (?:income )?tax\b")
_MAY_BE_A_LOSS = re.compile(r"\bnet\b|\bloss|\bexpense")
_A_PART = re.compile(r"\bwhich\b|\bthereof\b|^\W*incl|\bincluded\b")


@lru_cache(maxsize=8192)
def names_other_income(label: str) -> bool:
    """Whether a line with this name gives income that does not come from the company's own business."""
    name = plain_name(label)
    if _NEITHER.search(name):
        return False
    return bool(_EARNED.search(name) and not _NOT_EARNED.search(name) or _GAIN.search(name) and not _NOT_A_GAIN.search(name))


def names_all_other_income(label: str) -> bool:
    """Whether a line with this name may give all of it, as "Other income" does and "Interest income" does not."""
    return names_other_income(label) and bool(_ALL.fullmatch(plain_name(label)))


def _as_income(line: Line) -> Line:
    """Income that is listed among the costs, as "Finance income (8)", is given with a minus. Only a line that may be a loss is one."""
    label, amounts = line
    is_taken_off = names_other_income(label) and not _MAY_BE_A_LOSS.search(label) and all((amount or 0) <= 0 for amount in amounts)
    return label, [None if amount is None else abs(amount) for amount in amounts] if is_taken_off else amounts


def other_income_given(lines: List[Line]) -> Reading:
    """The other income among these lines, the first of which gives some."""
    return reading_of([_as_income(line) for line in lines], lambda label: names_other_income(label) and not _A_PART.search(label), names_all_other_income,
                      may_repeat=names_all_other_income)
