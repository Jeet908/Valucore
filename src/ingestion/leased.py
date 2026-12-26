"""
leased.py - Which lines give the shops, offices and machines a company rents and shows as its own.

They count as fixed assets wherever their lease debt counts. Under American rules the rent of an operating lease stays among the costs, so there neither does.
"""
from __future__ import annotations

import re
from typing import List

from src.ingestion.lines import Line, plain_name

_LEASED = (r"(?:\bright\W{1,3}(?:of|to)\W{1,3}use\b|\brou\b|\bleased (?:fixed )?assets?\b|\bassets? (?:(?:taken|held|acquired) )?under (?:\w+ )?leases?\b"
           r"|\bassets? (?:taken|acquired) on (?:\w+ )?leases?\b)")
_OWED = r"\b(?:liabilit|obligation|payable)"
_OPERATING = r"\boperating leases?\b"
# What is earned, paid or written off on them, and what came or went in the year.
_NO_BALANCE = (rf"{_OWED}|\bdeferred\b|\btax\b|\breceivables?\b|\bimpairment\b|\bdepreciation\b|\bamorti[sz]"
               r"|\b(?:additions?|acquisitions?|purchases?|payments?|paid|proceeds|disposals?|termination|gain|loss|interest|expenses?|obtained|recogni[sz]ed)\b")
# One line for them and for the assets the company owns: "Property, plant and equipment, including right-of-use assets".
_WITH_OTHERS = re.compile(rf"(?:,| and| &| with| plus|\bincl\w*)\W*(?:net )?{_LEASED}|{_LEASED}(?:\W+assets?)?(?: and| &| plus) ")


def names_leased_assets(label: str) -> bool:
    """Whether a line gives leased assets and nothing else, and their lease debt counts: "Right-of-use assets"."""
    name = plain_name(label)
    return bool(re.search(_LEASED, name)) and not re.search(rf"{_OPERATING}|{_NO_BALANCE}", name) and not _WITH_OTHERS.search(name)


def names_rented_assets(label: str) -> bool:
    """Whether a line gives the assets of an operating lease, whose rent is among the costs."""
    name = plain_name(label)
    return bool(re.search(_LEASED, name) and re.search(_OPERATING, name)) and not re.search(_NO_BALANCE, name)


def includes_leased_assets(label: str) -> bool:
    return bool(_WITH_OTHERS.search(label.lower()))


def starts_with_leased_assets(label: str) -> bool:
    """Whether a line is about the assets, and not about the lease debt: "Assets under finance lease"."""
    leased, owed = re.search(_LEASED, label.lower()), re.search(_OWED, label.lower())
    return bool(leased) and (owed is None or leased.start() < owed.start())


def with_operating_leases_named(rows: List[Line]) -> List[Line]:
    """The lines, where "Right-of-use assets" says that it is an operating lease if the file has such leases."""
    if not any(re.search(_OPERATING, label) and re.search(rf"{_OWED}|{_LEASED}", label) for label, _ in rows):
        return rows
    return [(f"operating lease {label}" if re.search(_LEASED, label) and not re.search(rf"{_OPERATING}|\bfinance leases?\b", label) else label, amounts)
            for label, amounts in rows]
