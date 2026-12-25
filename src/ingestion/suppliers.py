"""
suppliers.py - Which lines give what a company owes its suppliers, where the accounts tell the small enterprises from the others.

Indian law asks for these two lines under "Trade payables", which then has no amount of its own.
"""
from __future__ import annotations

import re

import pandas as pd

from src.ingestion.lines import plain_name

OTHER_SUPPLIERS = "trade payables to others"

_SMALL_FIRMS = re.compile(r"\bm?smes?\b|\bmses?\b|\bmicro\b.*\b(?:small|enterprises?)\b|\bsmall[- ]scale\b")
_NOT_A_BILL = re.compile(r"\b(?:interest|loans?|advances?|investments?|sales?|revenue|income|turnover|customers?|receivables?|provisions?|payments?|paid)\b")
_OTHER_THAN_SMALL = re.compile(r"\bother(?:s\b| than\b)")
# "Others", "Dues to others", "Trade payables - others", and what is left of "Total outstanding dues other than (a) above".
_THE_OTHERS = re.compile(r"(?:(?:(?:trade|accounts?) payables?|(?:(?:trade|sundry) )?creditors?)\W+)?(?:total )?(?:outstanding )?(?:(?:dues?|payable)\b ?)?(?:(?:to|of) )?"
                         r"(?:others?(?: (?:creditors|suppliers|parties|enterprises|trade payables?))?)?")


def owed_to_small_firms(label: str) -> bool:
    """Whether a line gives the bills of small enterprises, or those of all others: "Creditors other than micro and small enterprises"."""
    name = label.lower()
    return bool(_SMALL_FIRMS.search(name)) and not _NOT_A_BILL.search(name)


def owed_to_the_others(label: str) -> bool:
    """Whether a line gives the bills of all suppliers other than small enterprises, in a table that with_named_suppliers gave back."""
    return label.lower() == OTHER_SUPPLIERS or owed_to_small_firms(label) and bool(_OTHER_THAN_SMALL.search(label.lower()))


def is_part_of_the_bills(label: str) -> bool:
    return owed_to_small_firms(label) or owed_to_the_others(label)


def _are_the_others(name: str, above: str, below: str) -> bool:
    return bool(plain_name(name)) and _THE_OTHERS.fullmatch(plain_name(name)) is not None and any(map(owed_to_small_firms, (above, below)))


def with_named_suppliers(table: pd.DataFrame) -> pd.DataFrame:
    """The table with a name for the suppliers that it only calls "Others", or the like, next to the small enterprises."""
    if not len(table.columns):
        return table
    names = list(table.iloc[:, 0])
    texts = [name if isinstance(name, str) else "" for name in names]
    beside = zip(texts, ["", *texts], [*texts[1:], ""])
    others = {place for place, (name, above, below) in enumerate(beside) if _are_the_others(name, above, below)}
    if not others:
        return table
    named = table.copy()
    named.isetitem(0, [OTHER_SUPPLIERS if place in others else name for place, name in enumerate(names)])
    return named
