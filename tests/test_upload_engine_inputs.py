"""The uploaded-accounts forecast starts from the company's own last balance sheet."""
from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest

from src.engine.model3s import NoRevenueReported
from src.engine.orchestrator import ModelOrchestrator
from src.portal import database
from src.portal.database import Job, init_database, record_api_usage
from src.portal.plans import monthly_usage
from src.workers import tasks

FIXTURES = Path(__file__).parent / "fixtures"


def test_first_year_deducts_only_the_change_in_working_capital():
    data = json.loads((FIXTURES / "ind_as_fixture.json").read_text(encoding="utf-8"))
    base = ModelOrchestrator().run(data, scenarios=["Base"])["Base"]
    m, latest = base["model_output"], {k: data[k][-1] for k in ("receivables", "inventory", "payables")}
    change = (m.bs_receivables[0] + m.bs_inventory[0] - m.bs_payables[0]
              - (latest["receivables"] + latest["inventory"] - latest["payables"]))
    expected = m.is_ebit[0] * (1 - m.is_tax[0] / m.is_pbt[0]) + m.is_depreciation[0] + m.cf_cfi[0] - change
    assert base["ufcf"][0] == pytest.approx(expected)


def test_missing_balances_are_zero_not_sample_figures():
    output = ModelOrchestrator().run({"revenue": [100.0, 110.0], "cogs": [60.0, 66.0], "ebitda": [20.0, 22.0],
                                      "cash": [5.0, 6.0], "other_liabilities": [2.0, 3.0], "periods": ["FY24A", "FY25A"]}, scenarios=["Base"])["Base"]["model_output"]
    assert output.bs_debt == [0.0] * 5
    assert output.is_depreciation[0] == 0.0
    assert output.bs_share_capital == [0.0] * 5


@pytest.mark.parametrize("revenue", [None, [], [None, None, None], [900.0, 950.0, 0.0]])
def test_accounts_without_revenue_are_not_valued(revenue):
    data = json.loads((FIXTURES / "gaap_fixture.json").read_text(encoding="utf-8"))
    with pytest.raises(NoRevenueReported):
        ModelOrchestrator().run({**data, "revenue": revenue})


def test_an_upload_without_revenue_fails_plainly_and_is_not_charged(tmp_path):
    upload = tmp_path / "accounts.csv"
    upload.write_text("Particulars,FY24A,FY25A\nCash,100,120\nTotal Assets,900,950\n", encoding="utf-8")
    init_database()
    user_id, job_id = f"guest_{uuid.uuid4().hex}", str(uuid.uuid4())
    with database.SessionLocal() as db:
        db.add(database.User(id=user_id, email=f"{user_id}@guest.valucore.local", org_id=user_id, email_verified=True))
        db.commit()
        db.add(Job(id=job_id, user_id=user_id, tenant_id=user_id, kind="file_upload", status="pending",
                   workspace_path=str(tmp_path), input_name=upload.name))
        db.commit()
        record_api_usage(db, tenant_id=user_id, endpoint="/api/v1/model/generate-pack", job_id=job_id)

    run = getattr(tasks.generate_pack_task, "run", None)
    args = (job_id, user_id, str(upload))
    result = run(*args) if run else tasks.generate_pack_task(None, *args)

    assert result == {"status": "error", "error_code": "no_revenue"}
    with database.SessionLocal() as db:
        job = db.get(Job, job_id)
        assert (job.status, job.error_code, monthly_usage(db, user_id)) == ("failed", "no_revenue", 0)
