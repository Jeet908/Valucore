"""Saves made-up accounts to files the way people do, and reads them as the website reads an upload."""
from __future__ import annotations

import csv
from pathlib import Path

import openpyxl

from src.ingestion.ingester import UniversalIngester
from src.ingestion.normalizer import NormalizedFinancials


def typed(folder: Path, rows: list[list], separator: str = ",") -> Path:
    path = folder / "accounts.csv"
    with path.open("w", newline="", encoding="utf-8") as file:
        csv.writer(file, delimiter=separator).writerows(rows)
    return path


def saved_by_excel(folder: Path, rows: list[list]) -> Path:
    """Excel makes every line of a CSV as wide as the widest."""
    width = max(map(len, rows))
    return typed(folder, [[*row, *[""] * (width - len(row))] for row in rows])


def workbook(folder: Path, *sheets: list[list] | tuple[str, list[list]]) -> Path:
    """A workbook of these sheets, each given as its rows or as its name and its rows."""
    path, book = folder / "accounts.xlsx", openpyxl.Workbook()
    book.remove(book.active)
    for given in sheets:
        name, rows = given if isinstance(given, tuple) else (None, given)
        sheet = book.create_sheet(name)
        for row in rows:
            sheet.append(row)
    book.save(path)
    return path


FORMATS = [typed, saved_by_excel, workbook]


def read_file(path: Path) -> NormalizedFinancials:
    return UniversalIngester().ingest_file(str(path))
