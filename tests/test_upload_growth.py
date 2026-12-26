"""How fast the sales of an uploaded company grow in its forecast."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Sequence

import pytest

from src.engine.orchestrator import ModelOrchestrator
from src.ingestion.sales_forecast import MAX_START
from tests.made_files import read_file, workbook

REASON = "Signed orders for the next two years support this."
YEARS = ("FY22", "FY23", "FY24", "FY25")


def _run(folder: Path, sales: Sequence[float], **settings: Any) -> Dict[str, Any]:
    """The valuation of a company with these sales, the latest last."""
    years = YEARS[-len(sales):]
    lines: List[list] = [["Particulars (Rs in lakhs)", *years], ["Revenue from operations", *sales], ["Cost of materials consumed", *(s * 0.5 for s in sales)],
                         ["Other expenses", *(s * 0.3 for s in sales)], ["Profit before tax", *(s * 0.2 for s in sales)],
                         ["Total assets", *(s * 0.9 for s in sales)], ["Equity share capital", *(s * 0.9 for s in sales)],
                         ["Total equity and liabilities", *(s * 0.9 for s in sales)]]
    return ModelOrchestrator().run(read_file(workbook(folder, lines)).model_dump(), **settings)


def _growth_notes(result: Dict[str, Any]) -> List[str]:
    return [note for note in result["Base"]["model_notes"] if "Sales grew" in note]


@pytest.mark.parametrize("sales", [(7, 182), (100, 136), (100, 105, 400), (10, 40, 160, 640)], ids=["start-up", "just above", "one good year", "every year"])
def test_the_forecast_never_repeats_growth_above_the_limit(tmp_path: Path, sales: tuple) -> None:
    result = _run(tmp_path, sales)
    assert result["Base"]["drivers"].revenue_growth == result["Base"]["drivers"].revenue_cagr == MAX_START
    assert result["Base"]["model_output"].is_revenue == pytest.approx([sales[-1] * (1 + MAX_START) ** year for year in range(1, 6)])
    assert [round(result[name]["drivers"].revenue_growth, 4) for name in ("Bear", "Base", "Bull")] == [0.32, 0.35, 0.38]


@pytest.mark.parametrize("sales, growth", [((100, 134), 0.34), ((100, 135), 0.35), ((100000, 135001), 0.35001), ((100, 121, 144), 0.2), ((100, 100), 0.0), ((100, 60), -0.4)])
def test_growth_within_the_limit_is_used_as_measured(tmp_path: Path, sales: tuple, growth: float) -> None:
    result = _run(tmp_path, sales)
    assert result["Base"]["drivers"].revenue_growth == pytest.approx(growth)
    assert _growth_notes(result) == []


def test_the_reports_say_what_was_measured_and_what_is_used(tmp_path: Path) -> None:
    assert _growth_notes(_run(tmp_path, (7, 182))) == [
        "Sales grew 2,500.0% a year in the accounts. Unless the valuer sets another rate, the forecast uses 35% a year: "
        "few companies grow faster for five years. This limit is our assumption, not a published figure."]


def test_a_valuer_may_still_set_a_higher_growth(tmp_path: Path) -> None:
    result = _run(tmp_path, (7, 182), assumption_overrides=[{"field": "revenue_growth", "value_pct": 50, "reason": REASON}])
    assert result["Base"]["drivers"].revenue_growth == 0.5
    change = next(entry for entry in result["Base"]["assumption_log"] if entry["field"] == "revenue_growth")
    assert (change["calibrated_pct"], change["override_pct"]) == (35.0, 50.0)
