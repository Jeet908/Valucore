"""
units.py - The unit a set of accounts is kept in: full amounts, thousands, lakhs, crores and so on.

A file states its unit only where the word is about its amounts: beside a currency ("Rs in lakhs"),
after "in" ("Figures in crore") or alone in a heading ("(Lakhs)"). Anything else ("10 crore shares",
"Million Minds LLP") leaves it unsaid, so that whoever has the file can be asked. A wrong unit makes
a value thousands or millions of times too large.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from types import MappingProxyType

FULL_AMOUNTS = "Full amounts"
MULTIPLIERS: Mapping[str, float] = MappingProxyType({
    FULL_AMOUNTS: 1.0, "Thousands": 1e3, "Lakhs": 1e5, "Millions": 1e6, "Crores": 1e7, "Billions": 1e9,
})
# What can be chosen for a file that does not say: "full", "thousands", "lakhs", ...
CHOICES: Mapping[str, str] = MappingProxyType({unit.split()[0].lower(): unit for unit in MULTIPLIERS})
INDIAN_UNITS = frozenset({"Lakhs", "Crores"})

_WORDS = {
    FULL_AMOUNTS: r"full\s+(?:amounts?|figures)",
    "Thousands": r"thousands?|['\u2018\u2019`]?000(?:['\u2019]?s)?",
    "Lakhs": r"lakhs?|lacs",
    "Millions": r"millions?",
    "Crores": r"crores?",
    "Billions": r"billions?",
}
# Short forms can mean something else on their own: Bio Tech, Minneapolis MN, sales in LAC.
_SHORT = {"Lakhs": "|lac", "Millions": "|mn|mio|mln", "Billions": "|bn|bio"}
_SYMBOL = "[$\u20b9\u20ac\u00a3\u00a5]"
_CURRENCY = (rf"(?:{_SYMBOL}|\b(?:rs\.?|inr|usd|eur|gbp|jpy|chf|cny|rmb|sgd|hkd|aud|cad|aed|sar|zar"
             r"|rupees?|dollars?|euros?|pounds?|yen|yuan|francs?)(?!\w))")
_IN_CR = rf"(?:{_CURRENCY}\W{{0,3}}in|\bin\W{{0,3}}{_CURRENCY})\W{{0,3}}cr\b"  # "Rs. Cr" alone may head a credit column
_LETTER = {"Thousands": rf"|{_SYMBOL}\s?k\b", "Millions": rf"|{_SYMBOL}\s?mm?\b(?!/)", "Crores": rf"|{_IN_CR}"}
_FIELD_LETTER = {FULL_AMOUNTS: "|full", "Thousands": "|k", "Millions": "|mm?", "Crores": "|cr", "Billions": "|b"}

_EXCEPTIONS = re.compile(r"\b(?:except|excluding|other than)\b", re.I)
_COUNTS = re.compile(r"\b(?:shares|employees|headcount|users|customers|subscribers|volumes?|quantity|tonnes|tons)\b", re.I)
_WRITING = re.compile(rf"[^\W\d_]|['\u2018\u2019`]|{_SYMBOL}")


def _beside_a_currency(unit: str) -> re.Pattern[str]:
    words = _WORDS[unit] + _SHORT.get(unit, "")
    return re.compile(
        rf"{_CURRENCY}\W{{0,3}}(?:in\W{{0,3}})?(?:{words})\b"  # Rs in lakhs, INR (Crores), $'000
        rf"|(?<![\d+])(?<![\d+]\s)\b(?:{words})\s+(?:of\s+)?(?:u\.?s\.?\s+|indian\s+)?{_CURRENCY}"  # crores of rupees
        rf"{_LETTER.get(unit, '')}", re.I)


def _on_its_own(unit: str) -> re.Pattern[str]:
    words, any_form = _WORDS[unit], _WORDS[unit] + _SHORT.get(unit, "") + ("|cr" if unit == "Crores" else "")
    return re.compile(
        rf"\bin\s+(?:{any_form})\b(?=\s*(?:$|[^\w\s]|(?:unless|for|as)\b))"  # figures in lakhs
        rf"|\b(?:units?|scale|amounts?|figures|values?)\W{{1,3}}(?:{words})\b"  # Scale: Millions
        rf"|^\W*(?:{words})\W*$|[(\[]\s*(?:{words})\s*[)\]]", re.I)  # (Lakhs)


_WITH_CURRENCY = {unit: _beside_a_currency(unit) for unit in _WORDS}
_ALONE = {unit: _on_its_own(unit) for unit in _WORDS}
_IN_FIELD = {unit: re.compile(rf"(?<!\w)(?:{_WORDS[unit]}{_SHORT.get(unit, '')}{_FIELD_LETTER.get(unit, '')})(?!\w)", re.I)
             for unit in _WORDS}


def _named_in(text: str) -> set[str]:
    """The units one heading or label gives for its amounts. "In millions, except shares" is in millions."""
    amounts = _EXCEPTIONS.split(text, maxsplit=1)[0]
    counts = _COUNTS.search(amounts)
    return {unit for unit in _WORDS
            if _WITH_CURRENCY[unit].search(amounts) or (not counts and _ALONE[unit].search(amounts))}


def naming_a_unit(texts: Iterable[str]) -> list[str]:
    """Those of these headings, labels and notes that give a unit for the amounts."""
    return [text for text in texts if _WRITING.search(text) and _named_in(text)]


def stated_unit(texts: Iterable[str]) -> str | None:
    """The unit these headings, labels and notes state. None when they state none, or more than one."""
    named = {unit for text in naming_a_unit(set(texts)) for unit in _named_in(text)}
    return named.pop() if len(named) == 1 else None


def unit_in_field(written: object) -> str | None:
    """The unit a field names, such as "Crores", "INR Crores", "Cr" or "full". None when it names none."""
    named = [unit for unit, pattern in _IN_FIELD.items() if pattern.search(str(written or ""))]
    return named[0] if len(named) == 1 else None


def chosen_units(unit: str | None, currency: str | None) -> dict[str, str]:
    """What the person running the model says the amounts are in; {} when they say nothing."""
    name, code = unit_in_field(unit), str(currency or "").strip().upper()
    if str(unit or "").strip() and name is None:
        raise ValueError(f"'{unit}' is not a unit. Use one of: {', '.join(CHOICES)}.")
    if code and not re.fullmatch("[A-Z]{3}", code):
        raise ValueError("Give the currency as its three-letter code, such as INR or USD.")
    return {field: value for field, value in (("unit", name), ("currency", code)) if value}


def unit_label(unit: str | None) -> str:
    """The unit as printed beside an amount. Full amounts need none."""
    return "" if unit == FULL_AMOUNTS else str(unit or "")
