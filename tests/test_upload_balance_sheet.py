"""An uploaded file has to show what the company owns and owes, or it is refused."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

import pytest

from src.engine.history import BalanceSheetNotFound
from src.engine.orchestrator import ModelOrchestrator
from src.portal import database
from src.portal.database import Job
from src.portal.plans import monthly_usage
from src.workers import tasks
from tests.made_files import read_file, typed, workbook
from tests.upload_run import run_upload

YEARS = ["Particulars (Rs in lakhs)", "FY24", "FY25"]
PROFITS = [["Revenue from operations", 1000, 1100], ["Cost of goods sold", 600, 660], ["Employee costs", 180, 200], ["Depreciation", 50, 52],
           ["Finance costs", 35, 38], ["Profit before tax", 135, 150], ["Tax expense", 34, 38], ["Profit after tax", 101, 112]]
EQUIPMENT = ["Property, plant and equipment", 400, 430]
BALANCES = [EQUIPMENT, ["Cash and cash equivalents", 50, 60], ["Total assets", 700, 750], ["Borrowings", 400, 400], ["Total equity", 200, 250],
            ["Total equity and liabilities", 700, 750]]


def _base(folder: Path, *lines: List[Any], **options: Any) -> Dict[str, Any]:
    return ModelOrchestrator().run(read_file(typed(folder, [YEARS, *PROFITS, *lines])), **options)["Base"]


@pytest.mark.parametrize("lines", [
    [],
    [["Closing Stock", 90, 102]],
    [["Paid-up equity share capital", 100, 100], ["Other equity", 200, 281]],
    [["Cash and cash equivalents at the end of the year", 50, 60]],
    [EQUIPMENT, ["Total assets", 700, 750]],
    [["Total assets", 700, 750], ["Total equity", 200, 250]],
    [[name, 0, 0] for name, *_ in BALANCES],
], ids=["nothing else", "closing stock", "share capital and reserves", "cash of the cash flow statement", "assets alone", "debts left out", "only zeros"])
def test_profits_without_a_balance_sheet_are_refused(tmp_path: Path, lines: List[List[Any]]) -> None:
    with pytest.raises(BalanceSheetNotFound):
        _base(tmp_path, *lines)


def test_a_margin_set_by_the_valuer_does_not_replace_the_balance_sheet(tmp_path: Path) -> None:
    margin = [{"field": "ebitda_margin", "value_pct": 15, "reason": "Management accounts reviewed"}]
    with pytest.raises(BalanceSheetNotFound):
        _base(tmp_path, assumption_overrides=margin)


@pytest.mark.parametrize("lines", [
    BALANCES,
    [[name, first, ""] for name, first, _ in BALANCES],
    [[name, "", last] for name, _, last in BALANCES],
    [EQUIPMENT, ["Trade payables", 20, 25]],
    [EQUIPMENT, ["Borrowings", 0, 0]],
    [EQUIPMENT, ["Cash and cash equivalents", 50, 60], ["Share capital", 100, 100], ["Reserves and surplus", 351, 391]],
    [["Fixed assets", 400, 430], ["Net current assets", 200, 220], ["Shareholders' funds", 600, 650]],
], ids=["both years", "first year only", "last year only", "no loans", "loans of nil", "nothing owed, rounded", "net of what is owed"])
def test_one_balance_sheet_is_enough(tmp_path: Path, lines: List[List[Any]]) -> None:
    assert _base(tmp_path, *lines)["dcf_results"]["price_per_share"] > 0


def test_a_balance_sheet_on_a_sheet_of_its_own_counts(tmp_path: Path) -> None:
    together = read_file(workbook(tmp_path, ("Profit and loss", [YEARS, *PROFITS]), ("Balance sheet", [YEARS, *BALANCES])))
    price = ModelOrchestrator().run(together)["Base"]["dcf_results"]["price_per_share"]
    assert price == pytest.approx(_base(tmp_path, *BALANCES)["dcf_results"]["price_per_share"])


def test_a_refused_upload_asks_for_the_balance_sheet_and_is_not_charged(tmp_path: Path) -> None:
    result, job_id, user_id = run_upload(tmp_path, typed(tmp_path, [YEARS, *PROFITS]))
    assert result == {"status": "error", "error_code": "no_balance_sheet"}
    assert "balance sheet" in tasks.JOB_ERROR_GUIDANCE["no_balance_sheet"]
    with database.SessionLocal() as db:
        assert (db.get(Job, job_id).status, monthly_usage(db, user_id)) == ("failed", 0)


@pytest.mark.parametrize("years", [1, 2])
def test_depreciation_stays_a_cost_if_no_fixed_assets_are_listed(tmp_path: Path, years: int) -> None:
    rows = [[row[0], *row[-years:]] for row in (YEARS, *PROFITS, *(line for line in BALANCES if line is not EQUIPMENT))]
    base = ModelOrchestrator().run(read_file(typed(tmp_path, rows)))["Base"]
    sales, worn, before_wear = (sum(row[-years:]) for row in ([1000, 1100], [50, 52], [220, 240]))
    assert base["drivers"].avg_ebitda_margin == pytest.approx((before_wear - worn) / sales)
    assert any("list no fixed assets" in note for note in base["model_notes"])
