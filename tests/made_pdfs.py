"""Draws made-up accounts into PDF files, in the many ways accounting software, Excel and Word lay them out."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import pymupdf

LEFT, RIGHT, CENTRE = 0.0, 1.0, 0.5
Column = tuple[float, float]  # the point its texts are drawn from, and how much of a text stands to the left of it
YEARS_APART: tuple[Column, ...] = ((60, LEFT), (400, RIGHT), (500, RIGHT))


@dataclass(frozen=True)
class Look:
    """How a page is drawn. A cell with line breaks takes several lines, and the cells beside it stand at `beside` of its height."""

    columns: tuple[Column, ...] = YEARS_APART
    size: float = 9
    padding: float = 4  # between two lines of the table
    beside: float = 0
    ruled: bool = False
    font: str = "helv"
    twice: bool = False  # some programs print a text twice to make it bold
    turned: int = 0  # the page is drawn sideways, and shown upright all the same
    grouping: str = ","
    across: bool = False  # the page is wider than high


def shown(cell: object, grouping: str = ",") -> str:
    if not isinstance(cell, int):
        return "" if cell is None else str(cell)
    text = f"{abs(cell):,}".replace(",", grouping)
    return f"({text})" if cell < 0 else text


def draw_line(page: pymupdf.Page, top: float, cells: Sequence[object], look: Look) -> float:
    """Draws one line of the table and returns where the next one begins."""
    leading = look.size * 1.2
    texts = [shown(cell, look.grouping).split("\n") for cell in cells or [""]]
    tallest = max(map(len, texts))
    for lines, (point, share) in zip(texts, look.columns):
        start = top + (tallest - len(lines)) * leading * (look.beside if len(lines) < tallest else 0)
        for place, text in enumerate(lines):
            left = point - share * pymupdf.get_text_length(text, look.font, look.size)
            for moved in (0, 0.3) if look.twice else (0,):
                page.insert_text((left + moved, start + place * leading + look.size), text, fontsize=look.size, fontname=look.font)
    end = top + tallest * leading + look.padding
    if look.ruled:
        edges = [50, *(point + 6 for point, _ in look.columns[1:])]
        for left, right in zip(edges, edges[1:]):
            page.draw_rect(pymupdf.Rect(left, top - look.padding / 2, right, end - look.padding / 2))
    return end


def _turned(document: pymupdf.Document, angle: int) -> pymupdf.Document:
    sideways = pymupdf.open()
    for page in document:
        width, height = page.rect.width, page.rect.height
        copy = sideways.new_page(width=height, height=width)
        copy.show_pdf_page(copy.rect, document, page.number, rotate=angle)
        copy.set_rotation(angle)
    return sideways


def pdf(folder: Path, *pages: Sequence[Sequence[object]], look: Look = Look(), looks: Sequence[Look] = ()) -> Path:
    """A PDF with these rows of cells on its pages. A page may have a look of its own."""
    path = folder / "accounts.pdf"
    with pymupdf.open() as document:
        for rows, own in zip(pages, looks or [look] * len(pages)):
            width, height = pymupdf.paper_size("a4-l" if own.across else "a4")
            page, top = document.new_page(width=width, height=height), 50.0
            for cells in rows:
                top = draw_line(page, top, cells, own)
        (_turned(document, look.turned) if look.turned else document).save(path)
    return path
