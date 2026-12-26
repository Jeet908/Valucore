"""Operating profit in uploaded accounts comes from the file's own lines, or the file is refused."""
from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path

import pytest
from docx import Document
from openpyxl import load_workbook

from src.engine.history import OperatingProfitNotFound
from src.engine.orchestrator import ModelOrchestrator, _to_hist_dict
from src.ingestion.ingester import UniversalIngester
from src.portal import database
from src.portal.database import Job
from src.portal.plans import monthly_usage
from src.portal.word_report import build_word_report
from src.workers import tasks
from tests.upload_run import run_upload

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures"
BALANCES = {"Cash": (100, 120), "Trade receivables": (90, 100), "Property, plant and equipment": (300, 320),
            "Trade payables": (50, 55), "Borrowings": (100, 80)}
SALES = {"Revenue from operations": (1000, 1100), "Cost of materials consumed": (600, 650)}
CHARGES = {"Depreciation": (40, 42), "Finance costs": (10, 9)}


def _read(tmp_path: Path, lines: dict, years: str = "FY24A,FY25A") -> dict:
    path = tmp_path / "accounts.csv"
    rows = [",".join([f'"{label}"', *map(str, values)]) for label, values in lines.items()]
    path.write_text("\n".join([f"Particulars,{years}", *rows]), encoding="utf-8")
    return _to_hist_dict(UniversalIngester().ingest_file(str(path)))


def _price(data) -> float:
    return ModelOrchestrator().run(data, scenarios=["Base"])["Base"]["dcf_results"]["price_per_share"]


@pytest.mark.parametrize("plain, exported", [
    ("clean_infosys_ind_as.xlsx", "quirky_infosys_tally_ind_as.xlsx"),
    ("clean_microsoft_us_gaap.xlsx", "quirky_microsoft_zoho_us_gaap.xlsx"),
])
def test_the_same_figures_give_the_same_value_whatever_the_labels(plain, exported):
    read = [_to_hist_dict(UniversalIngester().ingest_file(str(ROOT / "inputs" / name))) for name in (plain, exported)]
    for line in ("revenue", "cogs", "ebitda", "depreciation", "ebit", "interest", "pbt", "tax", "pat"):
        assert read[0][line] == read[1][line], line
        assert None not in read[0][line], line
    assert _price(read[0]) == pytest.approx(_price(read[1]))


@pytest.mark.parametrize("lines", [
    {"Employee benefits expense": (100, 110), "Other expenses": (100, 120)},
    {"Salaries and wages": (100, 110), "Rent": (40, 50), "Selling and marketing": (60, 70)},
    {"Profit before tax": (150, 169)},
    {"Other income": (20, 30), "Profit before tax": (170, 199)},
    {"Tax expense": (40, 45), "Profit after tax": (110, 124)},
    {"EBIT": (160, 178)},
])
def test_operating_profit_is_worked_out_from_the_lines_the_file_has(tmp_path, lines):
    history = _read(tmp_path, {**SALES, **lines, **CHARGES, **BALANCES})
    assert history["ebitda"] == [200.0, 220.0]
    assert any("EBITDA is not reported" in note for note in history["history_notes"])
    assert ModelOrchestrator().run(history)["Base"]["drivers"].avg_ebitda_margin == pytest.approx(0.2)


def test_a_reported_operating_profit_or_loss_is_kept(tmp_path):
    history = _read(tmp_path, {**SALES, "EBITDA": (-50, -20), "Profit before tax": (999, 999), **CHARGES, **BALANCES})
    assert history["ebitda"] == [-50.0, -20.0]


def test_every_part_of_the_cost_of_goods_counts(tmp_path):
    history = _read(tmp_path, {
        "Revenue from operations": (1000, 1100), "Cost of materials consumed": (400, 450),
        "Purchases of stock-in-trade": (220, 230), "Changes in inventories of finished goods": (-20, -30),
        "Employee benefits expense": (100, 110), "Other expenses": (100, 120), **CHARGES, **BALANCES})
    assert history["cogs"] == [600.0, 650.0]
    assert history["ebitda"] == [200.0, 220.0]
    assert not any(history["inventory"])


def test_a_trial_balance_is_valued_from_its_ledgers(tmp_path):
    path = tmp_path / "tb.csv"
    path.write_text("Account Name,Debit,Credit\nChecking account,120,\nFurniture and equipment,320,\nBank loan,,80\n"
                    "Sales revenue,,1100\nCost of goods sold,650,\nSalaries,110,\nRent expense,50,\nMarketing,70,\n"
                    "Depreciation expense,42,\nInterest expense,9,\nIncome tax expense,45,\n", encoding="utf-8")
    history = _to_hist_dict(UniversalIngester().ingest_file(str(path)))
    assert (history["ebitda"], history["cash"], history["debt"]) == ([220.0], [120.0], [80.0])
    path.write_text(path.read_text(encoding="utf-8") + "Vehicle running expenses,25,\n", encoding="utf-8")
    assert _to_hist_dict(UniversalIngester().ingest_file(str(path)))["ebitda"] == [None]  # a cost not recognised


def test_current_and_deferred_tax_are_added(tmp_path):
    history = _read(tmp_path, {**SALES, "Profit before tax": (150, 169), "Current tax": (38, 43), "Deferred tax": (2, 2),
                               **CHARGES, **BALANCES})
    assert history["tax"] == [40.0, 45.0]


@pytest.mark.parametrize("lines", [
    {},  # no operating costs and no profit
    {"Employee benefits expense": (100, 110), "Zorblatt contribution": (30, 40)},  # a line nobody can place
])
def test_an_incomplete_income_statement_is_refused(tmp_path, lines):
    history = _read(tmp_path, {**SALES, **lines, **CHARGES, **BALANCES})
    assert history["ebitda"] == [None, None]
    with pytest.raises(OperatingProfitNotFound):
        ModelOrchestrator().run(history)


def test_profit_before_tax_alone_is_not_enough_when_debt_and_assets_carry_charges(tmp_path):
    history = _read(tmp_path, {**SALES, "Profit before tax": (150, 169), **BALANCES})
    assert history["ebitda"] == [None, None]


def test_a_valuer_can_give_the_margin_the_accounts_lack(tmp_path):
    margin = [{"field": "ebitda_margin", "value_pct": 15, "reason": "Management accounts reviewed"}]
    base = ModelOrchestrator().run(_read(tmp_path, {**SALES, **CHARGES, **BALANCES}), assumption_overrides=margin)["Base"]
    assert base["drivers"].avg_ebitda_margin == 0.15
    assert base["assumption_log"][0]["calibrated_pct"] is None


def test_missing_capital_spending_is_not_read_as_none(tmp_path):
    lines = {**SALES, "EBITDA": (200, 220), **CHARGES, **BALANCES}
    history = _read(tmp_path, lines)
    assert history["capex"] == [None, 62.0]  # fixed assets rose by 20 after 42 of depreciation
    single = {k: v[-1:] for k, v in history.items() if k in ("revenue", "cogs", "ebitda", "net_fixed_assets", "debt")}
    base = ModelOrchestrator().run({**single, "periods": ["FY25A"]})["Base"]
    first = base["model_output"]
    assert -first.cf_cfi[0] == pytest.approx(first.is_depreciation[0] * 1.10)  # replaced, growing with sales
    notes = " ".join(base["model_notes"])
    assert "Capital spending cannot be measured" in notes and "Revenue growth cannot be measured" in notes


def test_a_first_year_filled_with_zeros_changes_no_value(tmp_path):
    lines = {**SALES, "EBITDA": (200, 220), **CHARGES, **BALANCES}
    history = _read(tmp_path, {label: (0, *values) for label, values in lines.items()}, "FY23A,FY24A,FY25A")
    assert history["capex"] == [None, None, 62.0]
    assert _price(history) == pytest.approx(_price(_read(tmp_path, lines)))


def test_one_year_after_a_year_of_zeros_replaces_what_wears_out(tmp_path):
    lines = {**SALES, "EBITDA": (200, 220), **CHARGES, **BALANCES}
    history = _read(tmp_path, {label: (0, values[-1]) for label, values in lines.items()})
    base = ModelOrchestrator().run(history)["Base"]
    assert history["capex"] == [None, None]
    assert -base["model_output"].cf_cfi[0] == pytest.approx(base["model_output"].is_depreciation[0] * 1.10)
    assert any("Capital spending cannot be measured" in note for note in base["model_notes"])


def test_a_refused_upload_says_what_to_add_and_is_not_charged(tmp_path):
    _read(tmp_path, {**SALES, **CHARGES, **BALANCES})
    result, job_id, user_id = run_upload(tmp_path, tmp_path / "accounts.csv")
    assert result == {"status": "error", "error_code": "no_operating_profit"}
    assert "Profit before tax" in tasks.JOB_ERROR_GUIDANCE["no_operating_profit"]
    with database.SessionLocal() as db:
        assert (db.get(Job, job_id).status, monthly_usage(db, user_id)) == ("failed", 0)


def test_the_reports_say_how_missing_lines_were_worked_out(tmp_path):
    upload = tmp_path / "accounts.json"
    upload.write_text((FIXTURES / "ind_as_fixture.json").read_text(encoding="utf-8"), encoding="utf-8")
    result, _, _ = run_upload(tmp_path, upload)
    assert result["company"]["fair_value_per_share"] > 0

    said = "EBITDA is not reported, so it was worked out"
    word = Document(BytesIO(build_word_report(result)))
    workbook = load_workbook(result["_private_files"]["xlsx_model"])
    memo = Path(result["_private_files"]["investment_memo_md"]).read_text(encoding="utf-8")
    assert said in json.dumps(result["model_notes"])
    assert any(said in p.text for p in word.paragraphs)
    assert any(said in str(cell.value) for row in workbook["02_Assumptions"].iter_rows() for cell in row)
    assert said in memo
