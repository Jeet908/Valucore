"""
cash.py - The cash a company holds, in hand and in the bank, from all the lines that give it.

Indian law asks for "Cash and cash equivalents" and "Bank balances other than cash and cash equivalents" on two lines.
"""
from __future__ import annotations

import re
from typing import List, Optional

from src.ingestion.lines import Line, Series, add_rows, plain_name, without_parts

# The main line: "Cash and cash equivalents", "Cash & bank balances", "Cash and short-term investments".
_MAIN_LINE = re.compile(r"^(?:total )?cash(?:,| and| &)? (?:cash )?(?:equiv\w*|banks?|balances?|short.term|marketable|liquid|investments?|securities|deposits?)\b")
_ACCOUNT = r"(?:current|savings|checking) (?:accounts?|a/c)"
_AT_A_BANK = re.compile(rf"^(?:(?:fixed|term|short.term) )?(?:cash|balances?|deposits?|funds|{_ACCOUNT}) (?:at|in|with)\b.*\bbanks?\b|^bank deposits?\b"
                        rf"|\bbank\b.*\b{_ACCOUNT}$")
_HELD = re.compile(r"\b(?:cash|banks?|cheques|(?:savings|checking) accounts?)\b")
# Any other name of cash has no more words than these: "Cash paid to suppliers" and "Bank charges" are something else.
_WORDS = frozenset("cash bank banks balance balances deposit deposits account accounts a c cheque cheques checks drafts funds money petty unrestricted "
                   "fixed term short current savings checking total other and with in on at of the hand call".split())
_IN_BRACKETS = re.compile(r"\([^)]*\)")

_MONTHS = "january|february|march|april|may|june|july|august|september|october|november|december"
_NOT_HELD = re.compile(
    r"\b(?:loans?|overdraft|credit|interest|charges?|fees?|commission|accrued|borrowings?|dividends?|paid|received|acquired|sales?)\b"
    rf"|\b(?:opening|beginning|start|end|ending|closing|as (?:at|of|on)|{_MONTHS})\b")  # the cash flow statement gives these
# Money that the company cannot use freely, or not within a year.
_TIED_UP = re.compile(r"\brestricted\b|\bearmarked\b|\bun(?:paid|claimed)\b|\bmargin money\b|\bpledged?\b|\blien\b|\bescrow\b|\bsecurity\b|\bguarantees?\b|\bon behalf of\b"
                      r"|\bnon-?\W?current\b|\blong.term\b|\b(?:more than|over|beyond) (?:12|twelve|1|one|a) (?:months?|years?)\b")
_AND_RESTRICTED = re.compile(r"(?:,| and| &) restricted cash\b")  # one line for both


def _is_tied_up(label: str) -> bool:
    name = _AND_RESTRICTED.sub("", plain_name(label))
    return bool(_TIED_UP.search(name) and _HELD.search(name))


def names_cash_held(label: str) -> bool:
    """Whether a line gives money in hand or in the bank that the company can use: "Other bank balances", but not "Restricted cash"."""
    name = _AND_RESTRICTED.sub("", plain_name(label))
    if _is_tied_up(label) or _NOT_HELD.search(name):
        return False
    words = set(re.findall(r"[a-z]+", _IN_BRACKETS.sub("", name)))
    return bool(_MAIN_LINE.search(name) or _AT_A_BANK.search(name) or _HELD.search(name) and words <= _WORDS)


def cash_held(sheet: List[Line]) -> Optional[Series]:
    """All lines of cash added together, without counting a total and its parts twice. None when no line gives it."""
    held = [place for place, (label, _) in enumerate(sheet) if names_cash_held(label) and not _is_repeated(place, sheet)]
    if not held:
        return None
    tied = [place for place, line in enumerate(sheet) if _is_tied_up(line[0]) and line not in sheet[:place]]
    beside = without_parts(sorted([*held, *tied]), sheet)
    # Other lines may stand between a total and its parts.
    counted = {beside[at] for at in without_parts(range(len(beside)), [sheet[place] for place in beside])}
    taken_out = [[-amount if amount else amount for amount in sheet[place][1]] for place in tied if place not in counted]  # it is in a total
    return add_rows([*(sheet[place][1] for place in held if place in counted), *taken_out], 0)


def _is_repeated(place: int, sheet: List[Line]) -> bool:
    """Whether a line of cash above gives the same amounts in several years: a summary may call them by another name."""
    amounts = sheet[place][1]
    several = sum(bool(amount) for amount in amounts) > 1
    return several and any(above == amounts and names_cash_held(label) for label, above in sheet[:place])
