"""
intangibles.py - Which lines give the patents, software and other rights a company has bought. They wear out like its equipment.
"""
from __future__ import annotations

import re

from src.ingestion.lines import plain_name

_INTANGIBLE = re.compile(r"\bintangibles?\b")
# Goodwill does not wear out, and what is still being developed is not in use. The rest are no balances, or balances of something else.
_NOT_COUNTED = re.compile(r"goodwill|\bunder development\b|\bprogress\b|\bother (?:(?:non-?)?current )?assets?\b|\bliabilit|\btax\b|\bgross\b|\bimpairment\b"
                          r"|^(?:less\W+)?accumulated\b|(?<!accumulated )\bamorti[sz]"
                          r"|\b(?:payments?|paid|purchases?|additions?|acquisitions?|expenditure|proceeds|investments?)\b")
_WITH_GOODWILL = re.compile(r"\bincl\w*\b.*\bgoodwill\b")
_EQUIPMENT = re.compile(r"\b(?:property|plant|equipment|ppe|pp&e|tangible|net block)\b")


def mentions_intangibles(label: str) -> bool:
    return bool(_INTANGIBLE.search(label.lower()))


def names_equipment(label: str) -> bool:
    """Whether a line gives equipment by name, and not all fixed assets together."""
    return bool(_EQUIPMENT.search(label.lower()))


def names_intangibles(label: str) -> bool:
    """Whether a line gives bought intangibles and nothing else: "Other intangible assets", but not "Goodwill and intangible assets"."""
    name = plain_name(label)
    return mentions_intangibles(name) and not names_equipment(name) and not _NOT_COUNTED.search(name) and not _WITH_GOODWILL.search(label.lower())
