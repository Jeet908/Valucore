"""Forecast years follow the last reported year, and a file's years are read oldest first."""
from __future__ import annotations

import csv
from datetime import date
from pathlib import Path

import openpyxl
import pytest

from financial_engine.core.config import ModelConfiguration
from financial_engine.core.fiscal_years import (
    forecast_labels, in_time_order, names_a_forecast, names_part_of_a_year, same_year, time_order, year_end, year_notes,
)
from financial_engine.valuation.bank_model import FORECAST_YEARS
from src.engine.orchestrator import ModelOrchestrator
from src.erp import ERP_ADAPTERS
from src.ingestion.ingester import UniversalIngester
from tests.test_rate_sources import _settings

LINES = {  # oldest year first
    "Revenue from operations": (900, 1000, 1100),
    "Cost of materials consumed": (545, 600, 650),
    "Employee benefits expense": (92, 100, 110),
    "Other expenses": (95, 100, 120),
    "Depreciation": (38, 40, 42),
    "Finance costs": (11, 10, 9),
    "Cash": (80, 100, 120),
    "Trade receivables": (80, 90, 100),
    "Property, plant and equipment": (280, 300, 320),
    "Trade payables": (45, 50, 55),
    "Borrowings": (120, 100, 80),
}


# ── The year a heading names ─────────────────────────────────────────────────

@pytest.mark.parametrize("heading, year", [
    ("FY25A", 2025), ("FY2025", 2025), ("FY 25", 2025), ("FY'25", 2025), ("F.Y. 2025", 2025), ("2025", 2025), ("FY25E", 2025),
    ("2024-25", 2025), ("FY2024-25", 2025), ("FY 24-25", 2025), ("2024-2025", 2025), ("2024/25", 2025), ("2024–25", 2025),
    ("1999-00", 2000), ("FY99", 1999),
    ("Mar-25", 2025), ("Mar'25", 2025), ("March 2025", 2025), ("31-Mar-25", 2025), ("31-Mar-2025", 2025), ("31 March 2025", 2025),
    ("31/03/2025", 2025), ("31.03.25", 2025), ("2025-03-31", 2025), ("Dec 31, 2024", 2024),
    ("Year ended 31 March 2025", 2025), ("1-Apr-2024 to 31-Mar-2025", 2025), ("01/04/2024 - 31/03/2025", 2025),
    ("2025 (Audited)", 2025), ("FY25 (12 months)", 2025), ("Q4 FY25", 2025), ("2024-25 (Rs. in lakhs)", 2025),
])
def test_a_heading_gives_the_year_its_accounts_end_in(heading, year):
    assert year_end(heading) == year


@pytest.mark.parametrize("heading", ["", "Amount", "Current Year", "Y3A", "Year 3", "FY_Current", "Note 12", "Note No.",
                                     "Schedule 14", "Unnamed: 2", "col_25", "1.234"])
def test_a_heading_that_names_no_year_is_not_guessed(heading):
    assert year_end(heading) is None


def test_a_day_of_the_month_is_not_read_as_a_year_to_come():
    assert year_end(f"As at March {(date.today().year + 2) % 100}") is None


@pytest.mark.parametrize("heading", ["FY26E", "2026E", "2026 (E)", "FY2025-26E", "Mar-26F", "FY26 B", "Q1 FY26E", "Budget 2026", "FY26 Projected", "2026 Projection",
                                     "Forecast FY26", "Estimated 2026", "Planned 2026", "2026e", "Projected", "Est.", "Proj. 2025-26"])
def test_a_heading_can_mark_its_year_as_a_forecast(heading):
    assert names_a_forecast(heading)


@pytest.mark.parametrize("heading", ["FY25A", "FY25", "31 March 2025", "2025 (Audited)", "FY25 P", "Year ended 31 March 2025", "Feb-25", "2025 Final", "FY25 EUR", "2025 Bank",
                                     "Plant 2025", "Audited", "Provisional", "Established 2025"])
def test_a_reported_year_is_not_taken_for_a_forecast(heading):
    assert not names_a_forecast(heading)


@pytest.mark.parametrize("heading", ["Q1 FY25", "Q1FY25", "1QFY25", "Quarter ended 31 March 2025", "Quarterly", "H1 FY25", "Half year ended 30-Sep-24", "9M FY25", "9MFY25",
                                     "Nine months ended 31 December 2024", "3 months ended 30.06.2024", "Six Months 2024", "Month ended 31-Mar-25"])
def test_a_heading_can_be_for_a_part_of_the_year(heading):
    assert names_part_of_a_year(heading)


@pytest.mark.parametrize("heading", ["FY25", "Mar-25", "Year ended 31 March 2025", "12 months ended 31 March 2025", "Twelve months 2025", "31.03.2025", "Amount", "HQ 2025", "As at 9 March 2025"])
def test_a_whole_year_is_not_taken_for_a_part_of_it(heading):
    assert not names_part_of_a_year(heading)


@pytest.mark.parametrize("one, other", [
    ("As at 31 March 2025", "For the year ended 31 March 2025"), ("FY25", "31-Mar-25"), ("2024-25", "31.03.2025"), ("2025-03-31", "Mar'25"), ("FY25A", "2025"),
    ("1 April 2024 to 31 March 2025", "31/03/2025"), ("12/31/2024", "Dec 2024"), ("2024", "Year ended December 31, 2024"),
    ("Current year", "Figures for the current reporting period"), ("Previous Year", "P.Y."),
])
def test_two_headings_for_the_same_year(one, other):
    assert same_year(one, other) and same_year(other, one)


@pytest.mark.parametrize("one, other", [("FY25", "FY24"), ("31 March 2025", "30 September 2025"), ("2024-12-31", "31.03.2024"), ("12/31/2024", "03/31/2024"), ("Amount", "Amount"),
                                        ("FY25", "Current year"), ("Current year", "Previous year"), ("Current year", "Amount")])
def test_two_headings_that_are_not_for_the_same_year(one, other):
    assert not same_year(one, other) and not same_year(other, one)


def test_forecast_years_are_counted_from_the_last_reported_one():
    assert forecast_labels("FY26A", 5) == ["FY27E", "FY28E", "FY29E", "FY30E", "FY31E"]
    assert forecast_labels("31 March 2025", 2) == ["FY26E", "FY27E"]
    assert forecast_labels("FY99A", 2) == ["FY00E", "FY01E"]
    assert forecast_labels("Current Year", 3) == ["Year +1E", "Year +2E", "Year +3E"]


# ── The order of the years ───────────────────────────────────────────────────

@pytest.mark.parametrize("headings, order", [
    (["FY23A", "FY24A", "FY25A"], [0, 1, 2]),
    (["FY25A", "FY24A", "FY23A"], [2, 1, 0]),
    (["2024-25", "2022-23", "2023-24"], [1, 2, 0]),
    (["Q4 FY25", "Q3 FY25", "Q4 FY24"], [2, 1, 0]),
    (["Q3 FY25", "Q4 FY25"], [0, 1]),
    (["Current Year", "Previous Year"], [1, 0]),
    (["Previous Year", "Current Year"], [0, 1]),
    (["C.Y.", "P.Y."], [1, 0]),
    (["Figures for the current reporting period", "Figures for the previous reporting period"], [1, 0]),
    (["Amount", "Amount.1"], [0, 1]),
    (["Y1A", "Y2A", "Y3A"], [0, 1, 2]),
    (["FY25A", "Budget"], [0, 1]),
    ([], []),
])
def test_years_run_from_the_oldest_to_the_latest(headings, order):
    assert time_order(headings) == order


def test_every_yearly_line_moves_with_its_year():
    accounts = {"periods": ["FY25A", "FY24A"], "revenue": [1100, 1000], "tax": [None, 9], "metadata": {"unit": "Crores"},
                "arr": [5.0], "is_startup": False}
    assert in_time_order(accounts) == {**accounts, "periods": ["FY24A", "FY25A"], "revenue": [1000, 1100], "tax": [9, None]}
    assert accounts["revenue"] == [1100, 1000]


def test_the_reader_is_told_when_the_file_does_not_name_its_years():
    assert year_notes(["2023-24", "2024-25"]) == []
    (unnamed,) = year_notes(["Amount", "Amount.1"])
    assert year_notes([]) == [unnamed]
    assert "does not name its years" in unnamed and "last one is taken as the latest" in unnamed
    (relative,) = year_notes(["Previous Year", "Current Year"])
    assert "does not name its years" in relative and "taken as the latest" not in relative


# ── Uploaded files ───────────────────────────────────────────────────────────

def _rows(headings, newest_first=False):
    """The latest years of the same accounts under the headings given, which are listed oldest first."""
    turn, first = (-1 if newest_first else 1), -len(headings)
    return [["Particulars", *headings[::turn]], *([name, *figures[first:][::turn]] for name, figures in LINES.items())]


def _csv(folder: Path, rows) -> Path:
    path = folder / "accounts.csv"
    with path.open("w", newline="", encoding="utf-8") as file:
        csv.writer(file).writerows(rows)
    return path


def _xlsx(folder: Path, rows) -> Path:
    path, book = folder / "accounts.xlsx", openpyxl.Workbook()
    for row in rows:
        book.active.append(row)
    book.save(path)
    return path


def _valued(path: Path):
    accounts = UniversalIngester().ingest_file(str(path))
    base = ModelOrchestrator().run(accounts, scenarios=["Base"])["Base"]
    return accounts, base["model_output"].periods, base["dcf_results"]["price_per_share"]


@pytest.mark.parametrize("headings, first_forecast", [
    (["FY23A", "FY24A", "FY25A"], "FY26E"),
    (["FY2022-23", "FY2023-24", "FY2024-25"], "FY26E"),
    (["2022-23", "2023-24", "2024-25"], "FY26E"),
    (["31 March 2023", "31 March 2024", "31 March 2025"], "FY26E"),
    (["31-Mar-2023", "31-Mar-2024", "31-Mar-2025"], "FY26E"),
    (["Dec 31, 2022", "Dec 31, 2023", "Dec 31, 2024"], "FY25E"),
    (["2024", "2025", "2026"], "FY27E"),
    (["Year before", "Previous Year", "Current Year"], "Year +1E"),
])
def test_an_uploads_forecast_starts_after_its_last_reported_year(tmp_path, headings, first_forecast):
    _, forecast, _ = _valued(_csv(tmp_path, _rows(headings)))
    assert forecast[0] == first_forecast and len(set(forecast)) == 5


@pytest.mark.parametrize("write", [_csv, _xlsx])
@pytest.mark.parametrize("headings", [["FY23A", "FY24A", "FY25A"], ["2022-23", "2023-24", "2024-25"],
                                      ["31 March 2023", "31 March 2024", "31 March 2025"]])
def test_the_order_of_the_columns_does_not_change_the_value(tmp_path, headings, write):
    accounts, forecast, value = _valued(write(tmp_path, _rows(headings)))
    turned, turned_forecast, turned_value = _valued(write(tmp_path, _rows(headings, newest_first=True)))
    assert turned.periods == accounts.periods == headings
    assert turned.revenue == accounts.revenue == [900, 1000, 1100]
    assert (turned_forecast, turned_value) == (forecast, value) and value > 0


@pytest.mark.parametrize("numbers", ["Note", "Note No.", "Sch. No.", "Sr. No.", "S.No.", "Serial", "GL Code", "Ref"])
@pytest.mark.parametrize("headings", [["Previous Year", "Current Year"], ["Audited", "Provisional"]])
def test_a_column_of_reference_numbers_is_not_a_year(tmp_path, headings, numbers):
    rows = [[row[0], i or numbers, *row[1:]] for i, row in enumerate(_rows(headings))]
    accounts = UniversalIngester().ingest_file(str(_csv(tmp_path, rows)))
    assert accounts.periods == headings and accounts.revenue == [1000, 1100]


@pytest.mark.parametrize("headings", [["Amount", "Last Updated"], ["Current Balance", "Remarks"]])
def test_a_column_is_not_dropped_for_a_word_that_does_not_name_a_year(tmp_path, headings):
    assert UniversalIngester().ingest_file(str(_csv(tmp_path, _rows(headings)))).periods == headings


def test_a_trial_balance_is_headed_as_the_current_year(tmp_path):
    rows = [["Particulars", "Debit", "Credit"], ["Revenue from operations", "", 900], ["Cash", 400, ""]]
    accounts = UniversalIngester().ingest_file(str(_csv(tmp_path, rows)))
    assert accounts.periods == ["Current year"] and accounts.revenue == [900]


# ── Listed companies, banks and the sample ledgers ───────────────────────────

@pytest.mark.parametrize("last", ["FY24A", "FY25A", "FY26A"])
def test_a_listed_companys_forecast_starts_after_its_last_accounts(last):
    years = [f"FY{int(last[2:4]) - back}A" for back in (3, 2, 1, 0)]
    metadata = _settings(years=years)["metadata"]
    assert metadata["historical_years"] == years
    assert metadata["projection_years"] == forecast_labels(last, FORECAST_YEARS)


def test_settings_without_forecast_years_count_them_from_the_last_reported_one():
    config = ModelConfiguration.from_dict({"metadata": {"historical_years": ["FY25A", "FY26A"]}})
    assert config.metadata.projection_years == ["FY27E", "FY28E", "FY29E", "FY30E", "FY31E"]


@pytest.mark.parametrize("provider", sorted(ERP_ADAPTERS))
def test_a_sample_ledger_names_its_years(provider):
    adapter = ERP_ADAPTERS[provider]()
    sample = adapter.normalize_to_engine_payload(adapter.fetch_trial_balance("sample_demo_token"), metadata={"name": "Demo"})
    accounts = sample["historicals"]
    assert len(accounts["periods"]) == len(accounts["revenue"]) and None not in map(year_end, accounts["periods"])
