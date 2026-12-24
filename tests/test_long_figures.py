"""A company whose amounts are written in full, such as Rs 110,000,000,000, can still be read in every report."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import openpyxl
import pytest
from pptx import Presentation

from src.exporters import executive_pack, workbook_spec
from src.exporters.styles import ExcelStyles
from src.ingestion.units import chosen_units
from tests.excel_eval import Recalculated
from tests.test_blank_figures import FULL, YEARS
from tests.upload_run import run_upload

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def large(tmp_path_factory: pytest.TempPathFactory) -> dict:
    """The result for a company with sales of Rs 11,000 crore, typed in rupees."""
    accounts = tmp_path_factory.mktemp("large") / "accounts.csv"
    rows = [",".join([name, *(str(value * 10**8) for value in values)]) for name, values in FULL.items()]
    accounts.write_text("\n".join([",".join(["Particulars", *YEARS]), *rows]) + "\n", encoding="utf-8")
    return run_upload(accounts.parent, accounts, chosen_units("full", "INR"))[0]


# ── Excel ────────────────────────────────────────────────────────────────────

def _too_narrow(path: str) -> list[str]:
    """Cells that Excel would show as ####, because the figure is wider than its column."""
    book, figures = openpyxl.load_workbook(path), Recalculated(path)
    amounts = [(sheet, cell) for sheet in book for row in sheet.iter_rows() for cell in row
               if cell.number_format == ExcelStyles.currency_format]
    shown = [(sheet, cell, figures.value(sheet.title, cell.coordinate)) for sheet, cell in amounts]
    return [f"{sheet.title}!{cell.coordinate}: {value:,.2f}" for sheet, cell, value in shown
            if isinstance(value, (int, float)) and len(f"{value:,.2f}") > sheet.column_dimensions[cell.column_letter].width]


def test_every_figure_in_the_workbook_fits_its_column(large):
    assert _too_narrow(large["_private_files"]["xlsx_model"]) == []


def test_an_input_ten_times_larger_still_fits_its_column(large):
    book = openpyxl.load_workbook(large["_private_files"]["xlsx_model"])
    narrow = {f"{sheet.title}!{cell.column_letter}" for sheet in book for row in sheet.iter_rows() for cell in row
              if cell.number_format == ExcelStyles.currency_format and sheet.column_dimensions[cell.column_letter].width < 21}
    assert narrow == set()


@pytest.mark.parametrize("sales, width", [(1_071_174.0, 15), (110_000_000_000.0, 21)])
def test_columns_grow_only_for_long_figures(sales, width):
    statement = {"revenue": {"FY25": sales, "FY24": None}, "ebitda_margin": 0.25}
    scenario = {"income_statement": statement, "balance_sheet": {}, "dcf": {"wacc": 0.1, "sensitivity_matrix": [[1.0]]}}
    assert workbook_spec.amount_width({"Base": scenario, "company_model": None}) == width


# ── PDF ──────────────────────────────────────────────────────────────────────

def test_the_pdf_keeps_a_long_figure_on_one_line(large):
    import fitz

    with fitz.open(large["_private_files"]["pdf_tearsheet"]) as pdf:
        words = {word[4] for word in pdf[0].get_text("words")}
    assert {"90,000,000,000", "100,000,000,000", "110,000,000,000"} <= words


@pytest.mark.parametrize("value, text", [(400_000.0, "400,000"), (0.5, "0.5"), (0.1 + 0.2, "0.3")])
def test_a_figure_on_the_scale_of_the_chart(value, text):
    assert executive_pack._axis_text(value) == text


@pytest.fixture
def drawn(monkeypatch: pytest.MonkeyPatch):
    """Draws the PDF's chart and returns the figure, which is otherwise closed once it is saved."""
    figures = []
    monkeypatch.setattr(executive_pack.plt, "close", figures.append)

    def draw(sales: float, metadata: dict):
        years = [*YEARS, "FY2025-26", "FY2026-27", "FY2027-28", "FY2028-29", "FY2029-30"]
        by_year = dict.fromkeys(years, sales)
        Path(executive_pack.ExecutivePackCompiler()._generate_trajectory_chart(
            {"revenue": by_year, "ebitda": by_year, "hist_periods": YEARS}, years, metadata)).unlink()
        figures[-1].canvas.draw()  # saving measures the text at the picture's resolution, not the figure's
        return figures[-1]

    yield draw
    monkeypatch.undo()
    for figure in figures:
        executive_pack.plt.close(figure)


def test_the_chart_writes_its_scale_out_and_keeps_the_years_apart(drawn):
    figure = drawn(300_000_000_000.0, {"currency": "INR", "unit": "Full amounts"})
    for axis in figure.axes:
        assert "300,000,000,000" in [label.get_text() for label in axis.get_yticklabels()], "not 3 with 1e11 in a corner"
    years = [label.get_window_extent() for label in figure.axes[0].get_xticklabels()]
    gaps = [right.x0 - left.x1 for left, right in zip(years, years[1:])]
    assert min(gaps) > 0.1 * (years[1].x0 - years[0].x0), "a gap the eye can see"


@pytest.mark.parametrize("unit, named", [("Lakhs", "INR Lakhs"), ("Full amounts", "INR")])
def test_the_chart_names_the_unit_of_its_scale(drawn, unit, named):
    figure = drawn(1560.0, {"currency": "INR", "unit": unit})
    assert [axis.get_ylabel() for axis in figure.axes] == [f"Revenue ({named})", f"EBITDA ({named})"]


# ── Slides ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("value, decimals, text", [
    (110_000_000_000.0, 1, "110,000,000,000"), (-1_234_567.8, 1, "(1,234,568)"), (999_999.94, 1, "999,999.9"), (2452.87, 2, "2,452.87"),
])
def test_a_long_amount_is_written_without_decimals(value, decimals, text):
    assert executive_pack._fmt_currency(value, decimals) == text


def _line_width(text: str) -> float:
    """Points a figure takes at the tables' size of 8, in the slides' typeface."""
    return 8 * sum(0.507 if letter.isdigit() else 0.25 for letter in text)


def test_long_figures_stay_on_one_line_in_the_slides(large):
    slides = Presentation(large["_private_files"]["pptx_pitchbook"]).slides
    tables = [shape.table for slide in slides for shape in slide.shapes if shape.has_table]
    broken = [cell.text for table in tables for row in list(table.rows)[1:] for column, cell in zip(table.columns, row.cells)
              if cell.text[:1].isdigit() and _line_width(cell.text) > column.width.pt - 14.4]
    assert broken == []


# ── The results page ─────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def page(large: dict, tmp_path_factory: pytest.TempPathFactory) -> dict:
    if shutil.which("node") is None:
        pytest.skip("Node.js is not installed")
    saved = tmp_path_factory.mktemp("page") / "result.json"
    saved.write_text(json.dumps(large, default=str), encoding="utf-8")
    run = subprocess.run([shutil.which("node"), str(ROOT / "tests" / "js" / "long_figures.mjs"), str(saved)],
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def test_the_page_marks_the_thousands_of_a_price(page):
    assert page["prices"] == ["\u20b940,820,681", "\u20b92,452.87", "$999,999.99", "$1,234,568", "\u20b950.1", "$-12.50"]


def test_a_headline_figure_is_sized_to_its_card(page):
    for card in ("val-fair-price", "val-ev", "val-equity"):
        text, length = page["headline"][card]
        assert length == len(text) and "." not in text, f"{card} shows {text}"
    css = (ROOT / "src/portal/static/ledger-app.css").read_text(encoding="utf-8")
    assert "container-type: inline-size" in css and "cqi / var(--chars" in css
    assert ".heatmap-table { table-layout: auto; }" in css, "on a phone the grid scrolls sideways instead of overlapping"


def test_a_chart_label_is_as_wide_as_its_text_and_stays_on_the_chart(page):
    for label in page["labels"]:
        (left, right), (text, centre) = label["box"], label["text"]
        half = 6 * len(text) / 2
        assert left < centre - half and centre + half < right, f"{text} runs out of its label"
        assert 4 <= left and right <= 596, f"{text} touches the edge of the chart"


def test_the_bell_curve_shows_a_market_price_only_where_there_is_one(page):
    def labels(company: str) -> list[str]:
        return [text.split(":")[0] for text, _ in page[company] if ":" in text]

    assert labels("without a market price") == ["VaR 95%", "Median"], "a company without one has no price of zero"
    assert labels("with a market price") == ["VaR 95%", "Market", "Median"]


@pytest.mark.parametrize("chart, width, figures", [("without a market price", 600, 5), ("on a phone", 281, 2)])
def test_the_scale_of_the_bell_curve_can_be_read(page, chart, width, figures):
    scale = [(centre - 3 * len(text), centre + 3 * len(text)) for text, centre in page[chart] if ":" not in text]
    assert len(scale) == figures
    assert 4 <= scale[0][0] and scale[-1][1] <= width - 4, "clear of the edges"
    assert all(left[1] < right[0] for left, right in zip(scale, scale[1:])), "clear of each other"
