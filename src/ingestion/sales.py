"""
sales.py - Which lines of a set of accounts give the company's sales.

One line may give them ("Sales", "Revenue from operations"), or a total with its parts, or only the parts, and a
professional firm calls them fees or receipts. The line for the whole is taken where there is one. Otherwise the parts
are added together.
"""
from __future__ import annotations

import re
from functools import lru_cache
from typing import List, Optional, Sequence, Tuple

from src.ingestion.lines import Line, Series, add_rows, is_measure, plain_name, without_parts

_SALES = re.compile(r"(?<![a-z])sales?(?![a-z])|revenue|turnover")
# Income from the firm's own work, whatever it is called.
_OWN_WORK = re.compile(
    r"\b(?:services?|consult\w*|professional|contracts?|job ?work|labou?r|processing|installation|maintenance|repairs?|training"
    r"|licen[cs]\w*|royalt\w+|subscriptions?|tuition)\b.*\b(?:income|receipts?|received|earned|collected)\b"
    r"|\b(?:income|receipts?) from (?:services?|sales?|contracts?|profession|business|consult\w*)\b"
    r"|\bfees? (?:income|received|earned|collected)\b")
# Read as the sales only where no line above is found: "Total income" may hold interest too.
_ANY_INCOME = re.compile(r"^(?:total |gross )?(?:income|receipts?)(?: from operations?)?$|^(?:commissions?|brokerage) (?:income|received|earned)$")
# What a start-up reports beside its revenue. Never a part of it.
_MEASURES = re.compile(r"\b(?:gmv|arr|mrr)\b|recurring revenue|gross merchandise")

# Balances, costs, counts and ratios that only mention sales.
_NOT_SALES = re.compile(
    r"cost|expens|expenditure|other income|non-?operating|discontinued|segment|\binter-?\s?(?:company|branch|unit|group)"
    r"|deferred|unearned|unbilled|\badvances?\b|receivable|payable|outstanding|\bheld\b|\bfor sale|\bafter[- ]?sales?\b"
    r"|\b(?:profit|loss|gain|surplus|proceeds|commission|discounts?|rebates?|tax|gst|vat|duty|cess|royalty|interest)\b.*"
    r"\b(?:on|from|for|of) (?:the )?sales?\b"
    r"|(?<![a-z])sales? (?:tax|promotions?|commissions?|incentives?|bonus|staff|team|force|personnel|people|persons?|employees?"
    r"|salar\w+|wages|executives?|managers?|agents?|office|travel\w*|training|conference|meets?|meetings?|events?|campaigns?"
    r"|literature|samples|support|software|tools|vehicles?|freight|insurance|marketing|admin\w*|distribution|overheads?|discounts?"
    r"|rebates?|targets?|orders?|ledger|control|register|returns?|units?|price)\b|(?<![a-z])sales? (?:and|&) (?:marketing|distribution|admin)"
    r"|revenue (?:reserves?|stamps?|shar\w+|authorit\w+|department|deficit)\b"
    r"|(?<![a-z])sales? of\b[^()]*\b(?:assets?|investments?|shares?|securities|mutual funds?|subsidiar\w+|undertaking|stake|ppe|property, plant)\b"
    r"|\b(?:volumes?|quantit\w+|qty|number of|retention|churn|mix|margin|days|of which)\b"
    r"|\((?:in )?(?:nos?\.?|numbers?|units?|tonn?es?|tons?|mt|kgs?|litres?)\)|(?<!as )\bper\b"
    r"|\b(?:inventory|stock|assets?|debtors?|creditors?|receivables?|payables?|employees?|staff|capital)\b.{0,20}\bturnover\b"
    r"|\bturnover tax\b|\b(?:output|input)\b|\b(?:previous|prior|last) (?:year|period)\b"
    r"|\b(?:budget\w*|project(?:ed|ions?)|forecast\w*|estimat\w+|planned|target\w*)\b")
_RETURNS = re.compile(r"(?<![a-z])sales? returns?\b|\breturns? inwards?\b|\breturns and allowances\b|\bgoods returned\b")
_DEDUCTED = re.compile(r"^\W*(?:less|deduct)\b.*\b(?:returns?|discounts?|rebates?|allowances?|excise|dut(?:y|ies)|gst|vat|tax(?:es)?|cess"
    r"|inter-?\s?(?:company|branch|unit|group))\b")

_OTHER_INCOME = re.compile(r"other income|interest (?:income|received)|dividends? (?:income|received)|non-?operating income")
# Where the statement of income ends. Below it, sales are repeated by quarter, by product or by region.
_PROFIT = re.compile(
    r"\b(?:profit|loss|surplus|earnings|income) (?:before|after|for the)\b|\b(?:ebitda|ebit|pbt|pat|pbdit|pbit)\b"
    r"|(?<!other )\b(?:net|operating) (?:profit|income|loss|earnings|surplus)\b")

_BY = re.compile(r"^(?:by|to|add)\b\W*")  # "By Sales"
_ASIDE = re.compile(r"\b(?:before|as per|refer|see|notes?)\b.*$")  # "Sales (refer note 14)"
_NOISE = frozenset("rs inr usd eur gbp in lakh lakhs lac lacs crore crores cr mn million millions thousand thousands amount amounts".split())
# Words that do not narrow the sales down to a part of them.
_WHOLE = frozenset("total net gross operating sales sale revenue revenues turnover income receipts receipt account accounts ac from of the "
                   "for during and with year years ended period annual operations operation contracts contract customers company".split())
_TOTAL, _NET, _PLAIN, _GROSS = range(4)


@lru_cache(maxsize=4096)
def _name(label: str) -> str:
    return _ASIDE.sub("", _BY.sub("", plain_name(label))).strip()


@lru_cache(maxsize=4096)
def _words(label: str) -> Tuple[str, ...]:
    name = re.sub(r"(?<![a-z])sales? ?(?:&|and|/|\+) ?services?\b", "sales", _name(label))
    return tuple(word for word in re.findall(r"[a-z]{2,}", name) if word not in _NOISE and not re.fullmatch("[ivx]+", word))


def _is_own_sales(label: str) -> bool:
    name = _name(label)
    named = _SALES.search(name) or _OWN_WORK.search(name) or "total income from operations" in name
    return bool(named) and not _NOT_SALES.search(name) and not is_measure(label) and not _MEASURES.search(name)


def _is_any_income(label: str) -> bool:
    return bool(_ANY_INCOME.match(" ".join(_words(label))))


def _is_measure(label: str) -> bool:
    return bool(_MEASURES.search(_name(label)))


def names_sales(label: str) -> bool:
    """Whether a line with this name gives sales, or what a firm may have in place of them."""
    return _is_own_sales(label) or _is_any_income(label) or _is_measure(label)


def lowers_sales(label: str) -> bool:
    """Whether a line with this name is taken off the sales, such as "Sales returns" or "Less: Excise duty"."""
    name = label.lower()
    return bool(_RETURNS.search(name) or _DEDUCTED.search(name))


def _standing(label: str) -> int:
    """How surely a line with no narrower name gives the whole: a total, then net sales, then "Sales", then gross sales."""
    words = re.findall("[a-z]+", label.lower())
    return next((standing for standing, word in ((_TOTAL, "total"), (_NET, "net"), (_GROSS, "gross")) if word in words), _PLAIN)


def _statement_of_income(rows: Sequence[Line]) -> Sequence[Line]:
    first = next((place for place, (label, _) in enumerate(rows) if names_sales(label)), len(rows))
    end = next((place for place in range(first, len(rows)) if _PROFIT.search(rows[place][0])), len(rows))
    return rows[:end]


def _taken_off(rows: Sequence[Line], sales: Sequence[int]) -> List[int]:
    """Returns wherever they stand, and other deductions directly below a line of sales."""
    found: List[int] = []
    for place, (label, _) in enumerate(rows):
        if _RETURNS.search(label) or (_DEDUCTED.search(label) and (place - 1 in sales or place - 1 in found)):
            found.append(place)
    return found


def _whole_or_parts(rows: Sequence[Line], lines: Sequence[int]) -> Optional[Series]:
    """What these lines give together. None when there are none, or only a total that holds other income too."""
    def holds_other_income(place: int) -> bool:
        label = rows[place][0]
        return _standing(label) == _TOTAL and "operations" not in label and any(_OTHER_INCOME.search(above) for above, _ in rows[:place])

    def rank(place: int) -> Tuple[bool, int]:
        return "from operations" not in rows[place][0], _standing(rows[place][0])

    whole = sorted((place for place in lines if set(_words(rows[place][0])) <= _WHOLE and not holds_other_income(place)), key=rank)
    if any(_SALES.search(rows[place][0]) for place in whole if "from operations" not in rows[place][0]):
        # Beside its sales, "Total income from operations" is the operating profit of an American company.
        whole = [place for place in whole if _SALES.search(rows[place][0])]
    parts = [place for place in lines if not set(_words(rows[place][0])) <= _WHOLE]
    if whole:
        best, others = whole[0], whole[1:]
        if rank(best) < (True, _PLAIN) or any(_standing(rows[place][0]) == _GROSS for place in others):
            return rows[best][1]
        parts = [best, *parts]
    if not parts:
        return None
    taken_off = _taken_off(rows, lines)
    signed = [(label, [None if v is None else -abs(v) for v in values] if place in taken_off or label.startswith("less") else values)
              for place, (label, values) in enumerate(rows)]
    return add_rows([signed[place][1] for place in without_parts([*parts, *taken_off], signed)], 0)


def sales_of(rows: Sequence[Line]) -> Optional[Series]:
    """The sales of each year from the named lines of the accounts, or None when none of them gives any."""
    income = _statement_of_income(rows)
    for wanted in (_is_own_sales, _is_any_income):
        lines = [place for place, (label, _) in enumerate(income) if wanted(label)]
        if found := _whole_or_parts(income, lines):
            return found
    with_other_income = [values for label, values in income if _is_own_sales(label) or _is_any_income(label)]
    measures = [values for label, values in income if _is_measure(label)]
    return next(iter([*with_other_income, *measures]), None)
