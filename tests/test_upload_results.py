"""Everything shown beside an upload's value agrees with it: page, PDF, PowerPoint and saved result."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from openpyxl import load_workbook
from pptx import Presentation

from src.engine.orchestrator import ModelOrchestrator
from src.ingestion.ingester import UniversalIngester
from tests.upload_run import run_upload

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures"
CSV = """{head}
Revenue from operations,1000,1100
Cost of materials consumed,600,650
Employee benefits expense,100,110
Other expenses,100,120
Depreciation,40,42
Finance costs,10,9
Cash,100,120
Trade receivables,90,100
"Property, plant and equipment",300,320
Trade payables,50,55
Borrowings,100,80
"""


def _accounts(name: str = "ind_as_fixture") -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def _upload(tmp_path: Path, data: dict) -> dict:
    path = tmp_path / "accounts.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return run_upload(tmp_path, path)[0]


def _upload_csv(tmp_path: Path, head: str) -> dict:
    path = tmp_path / "accounts.csv"
    path.write_text(CSV.format(head=head), encoding="utf-8")
    return run_upload(tmp_path, path)[0]


def _tables(path: str) -> list[list[list[str]]]:
    return [[[cell.text for cell in row.cells] for row in shape.table.rows]
            for slide in Presentation(path).slides for shape in slide.shapes if shape.has_table]


@pytest.mark.parametrize("name", ["ind_as_fixture", "gaap_fixture"])
def test_each_grid_cell_is_what_the_engine_gives_at_those_rates(name):
    base = ModelOrchestrator().run(_accounts(name))["Base"]
    dcf = base["dcf_results"]
    rates, growths, grid = dcf["sensitivity_row_values"], dcf["sensitivity_col_values"], dcf["sensitivity_matrix"]
    assert grid[2][2] == pytest.approx(dcf["price_per_share"], rel=1e-12)
    for i in (0, 2, 4):
        for j in (0, 4):
            at = [{"field": "discount_rate", "value_pct": rates[i] * 100, "reason": "Checking a grid cell"},
                  {"field": "terminal_growth", "value_pct": growths[j] * 100, "reason": "Checking a grid cell"}]
            again = ModelOrchestrator().run(_accounts(name), scenarios=["Base"], assumption_overrides=at)["Base"]
            assert grid[i][j] == pytest.approx(again["dcf_results"]["price_per_share"], rel=1e-4)


def test_a_growth_rate_set_by_the_valuer_is_the_centre_of_the_grid():
    growth = [{"field": "terminal_growth", "value_pct": 3, "reason": "Mature market, low growth"}]
    dcf = ModelOrchestrator().run(_accounts(), assumption_overrides=growth)["Base"]["dcf_results"]
    assert dcf["sensitivity_col_values"][2] == dcf["terminal_growth_rate"] == 0.03
    assert dcf["sensitivity_matrix"][2][2] == pytest.approx(dcf["price_per_share"])


def test_the_page_gets_a_grid_and_simulation_centred_on_the_issued_value(tmp_path):
    result = _upload(tmp_path, _accounts())
    issued, grid, runs = result["company"]["fair_value_per_share"], result["sensitivity"], result["monte_carlo"]
    assert grid["center_growth"] == 0.05
    assert grid["matrix"][2][2] == issued
    assert (grid["row_values"][2], grid["col_values"][2]) == (grid["center_wacc"], grid["center_growth"])
    assert runs["iterations"] == sum(runs["histogram_counts"]) == 10_000
    assert runs["median_price"] == pytest.approx(issued, rel=0.02)


def test_nothing_is_compared_with_a_market_price_the_file_does_not_give(tmp_path):
    result = _upload(tmp_path, _accounts())
    assert result["company"]["current_market_price"] is None and result["company"]["upside_pct"] is None
    assert result["sensitivity"]["current_market_price"] is None
    assert result["monte_carlo"]["prob_undervalued"] is None


def test_a_market_price_in_the_file_is_compared(tmp_path):
    accounts = _accounts()
    result = _upload(tmp_path, {**accounts, "metadata": {**accounts["metadata"], "current_market_price": 100}})
    company = result["company"]
    assert company["upside_pct"] == pytest.approx((company["fair_value_per_share"] / 100 - 1) * 100, abs=0.01)
    assert result["monte_carlo"]["prob_undervalued"] > 90


def test_the_pitchbook_prints_the_rates_and_values_the_model_used(tmp_path):
    result = _upload(tmp_path, _accounts())
    tables = _tables(result["_private_files"]["pptx_pitchbook"])
    grid = next(t for t in tables if t[0][0].startswith("WACC"))
    capital = dict(next(t for t in tables if t[1][0].startswith("Risk-Free"))[1:])
    assert grid[0][1:] == ["4.0%", "4.5%", "5.0%", "5.5%", "6.0%"]
    assert float(grid[3][3].replace(",", "")) == result["company"]["fair_value_per_share"]
    assert capital["Equity Risk Premium (ERP)"] == "7.00%"
    assert capital["Asset / Equity Beta"] == "0.90"
    assert capital["Cost of Equity (Ke = Rf + Beta×ERP)"] == "12.80%"
    assert capital["Target Capital Structure (E / D)"] == "80% / 20%"


def test_an_unnamed_currency_and_unit_are_said_to_be_assumed(tmp_path):
    result = _upload_csv(tmp_path, "Particulars,FY24A,FY25A")
    notes = " ".join(result["model_notes"])
    assert (result["company"]["currency"], result["company"]["unit"]) == ("INR", "Crores")
    assert "does not name its currency: INR is assumed" in notes
    assert "does not say what unit its amounts are in: Crores is assumed" in notes
    sheet = load_workbook(result["_private_files"]["xlsx_model"])["08_Raw_Data"]
    lines = {row[0].value for row in sheet.iter_rows(min_row=5)}
    assert "Revenue" in lines and not lines & {"Currency Named", "Unit Named", "History Notes"}


@pytest.mark.parametrize("words,currency,unit", [
    ("USD millions", "USD", "Millions"), ("USD billions", "USD", "Billions"), ("₹ in millions", "INR", "Millions"),
    ("INR million", "INR", "Millions"), ("Rs in lakhs", "INR", "Lakhs"),
])
def test_a_named_currency_and_unit_are_read_from_the_file(tmp_path, words, currency, unit):
    path = tmp_path / "accounts.csv"
    path.write_text(CSV.format(head=f"Particulars ({words}),FY24A,FY25A"), encoding="utf-8")
    read = UniversalIngester().ingest_file(str(path))
    assert (read.currency, read.unit) == (currency, unit)
    assert read.currency_named and read.unit_named


def test_json_without_a_currency_says_so_too(tmp_path):
    accounts = _accounts()
    accounts["metadata"] = {"name": "No Units Ltd"}
    result = _upload(tmp_path, accounts)
    assert "INR is assumed" in " ".join(result["model_notes"])


def test_inputs_the_file_cannot_give_are_listed(tmp_path):
    notes = " ".join(_upload(tmp_path, _accounts())["model_notes"])
    assert "10 shares are assumed" in notes
    assert "beta 0.9" in notes and "equity risk premium 7%" in notes and "Long-term growth of 5%" in notes


def test_inputs_the_valuer_set_are_not_called_assumed():
    rates = [{"field": "discount_rate", "value_pct": 14, "reason": "Agreed with the client"},
             {"field": "terminal_growth", "value_pct": 3, "reason": "Mature market, low growth"}]
    notes = " ".join(ModelOrchestrator().run(_accounts(), assumption_overrides=rates)["Base"]["model_notes"])
    assert "beta" not in notes and "Long-term growth" not in notes


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_the_results_page_shows_the_issued_value(tmp_path):
    result = _upload_csv(tmp_path, "Particulars (USD millions),FY24A,FY25A")
    saved = tmp_path / "result.json"
    saved.write_text(json.dumps(result), encoding="utf-8")
    run = subprocess.run([shutil.which("node"), str(ROOT / "tests" / "js" / "upload_results.mjs"), str(saved)],
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    shown = json.loads(run.stdout)
    issued = f"${result['company']['fair_value_per_share']:.2f}"
    assert shown["val-fair-price"] == shown["prec-price"] == issued
    assert shown["val-market-comparison"] == "No market price to compare with"
    assert shown["val-ev"].endswith(" M") and shown["prec-ev"].endswith(" M")
    assert shown["mc-prob-undervalued"] == "--"
    assert "%" not in shown["val-mc-undervalued"]
    assert shown["notes"] == result["model_notes"]
    assert not [note for note in shown["notes"] if "currency" in note or "unit its" in note]
