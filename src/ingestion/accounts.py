"""
accounts.py - Reads an uploaded file into the accounts a valuation runs on, with what the file says
about its amounts and what was chosen instead by the person running the model.
"""
from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from financial_engine.core.fiscal_years import in_time_order
from src.ingestion.ingester import UniversalIngester
from src.ingestion.normalizer import NormalizedFinancials
from src.ingestion.units import MULTIPLIERS, chosen_units, unit_in_field

_NOT_SAID = {
    "currency": "The file does not name its currency",
    "unit": "The file does not clearly say what unit its amounts are in",
}


@dataclass(frozen=True)
class UploadedAccounts:
    """The figures of a file and its details. `metadata["unit"]` is None while nobody has said what it is."""

    figures: NormalizedFinancials | dict[str, Any]
    metadata: dict[str, Any]
    currency_named: bool
    notes: tuple[str, ...] = ()


def read_accounts(path: Path) -> UploadedAccounts:
    """Reads a file in any supported format. Raises ValueError when no accounts are found in it."""
    if path.suffix.lower() == ".json" and (own := _in_our_layout(path)) is not None:
        return own
    read = UniversalIngester().ingest_file(str(path))
    if all(value is None for value in [*read.revenue, *read.total_assets]):
        raise ValueError(
            f"Could not detect Revenue or Total Assets in '{path.name}'. The accounts need a column with the names of the lines "
            "(such as Revenue, Cash and Total assets) and a column of amounts for each year, or the Debit and Credit columns "
            "of a trial balance."
        )
    metadata = {"name": path.stem, "standard": read.standard, "currency": read.currency, "unit": read.unit,
                "fy_end_month": read.fiscal_year_end}
    return UploadedAccounts(read, metadata, read.currency_named)


def _in_our_layout(path: Path) -> UploadedAccounts | None:
    """Accounts in the engine's own JSON layout. None for JSON that holds a table, which is read like a sheet."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON file '{path.name}': {exc}") from exc
    if not isinstance(data, dict) or not (isinstance(data.get("revenue"), list) or "metadata" in data):
        return None
    beside_the_figures = {field: data[field] for field in _NOT_SAID if data.get(field)}
    given = {**beside_the_figures, **(data.get("metadata") or {"name": path.stem})}
    metadata = {**given, "currency": str(given.get("currency") or "INR").strip().upper(),
                "unit": unit_in_field(given.get("unit"))}
    return UploadedAccounts(in_time_order({**data, "history_notes": []}), metadata, bool(given.get("currency")))


def in_chosen_units(read: UploadedAccounts, wanted: Mapping[str, Any]) -> UploadedAccounts:
    """The accounts in the unit and currency asked for, where any are. A note says what the file itself says."""
    chosen = chosen_units(wanted.get("unit"), wanted.get("currency"))
    said = {"currency": read.metadata["currency"] if read.currency_named else None, "unit": read.metadata["unit"]}
    used = {"currency": read.metadata["currency"], "unit": read.metadata["unit"], **chosen}
    units = {**used, "multiplier": MULTIPLIERS.get(used["unit"])}
    figures = {**read.figures, **units, "metadata": {**(read.figures.get("metadata") or {}), **used}} \
        if isinstance(read.figures, dict) else read.figures.model_copy(update=units)
    return replace(read, figures=figures, metadata={**read.metadata, **used}, notes=_notes(said, chosen, used))


def _notes(said: Mapping[str, str | None], chosen: Mapping[str, str], used: Mapping[str, str | None]) -> tuple[str, ...]:
    notes = []
    for field, not_said in _NOT_SAID.items():
        if field in chosen and chosen[field] != said[field]:
            file_says = f"The file gives its amounts in {said[field]}" if said[field] else not_said
            notes.append(f"{file_says}. Chosen when the model was run: {chosen[field]}.")
        elif said[field] is None and used[field] is not None:
            notes.append(f"{not_said}: {used[field]} is assumed.")
    return tuple(notes)
