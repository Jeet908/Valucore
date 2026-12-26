"""The what-if simulator and diagnostics use the inputs the valuation was issued on, or refuse."""
from __future__ import annotations

import json
import shutil
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import app
from src.engine.upload_whatif import UPLOAD_MODEL_FILE, load_upload_model, solve_base, solve_what_if
from src.portal import database
from src.portal.database import Job, User, create_api_key, init_database
from src.workers import tasks

FIXTURES = Path(__file__).parent / "fixtures"
FEW_LINES = ("Particulars (Rs in lakhs),FY24A,FY25A\nRevenue from operations,1000,1100\nCost of materials consumed,600,650\nEBITDA,200,220\n"
             "Cash and cash equivalents,10,12\nOther current liabilities,5,6\n")


def _headers(user_id: str) -> dict:
    with database.SessionLocal() as db:
        _, secret = create_api_key(db, tenant_id=user_id, name="What-if", scopes=["diagnostics:read"], rate_limit_per_min=60)
    return {"X-API-Key": secret}


def _job(workspace: Path, kind: str = "file_upload", input_name: str | None = None, **fields) -> tuple[str, str]:
    init_database()
    user_id, job_id = f"user_{uuid.uuid4().hex}", str(uuid.uuid4())
    with database.SessionLocal() as db:
        db.add(User(id=user_id, email=f"{user_id}@example.com", org_id=user_id, email_verified=True))
        db.commit()
        db.add(Job(id=job_id, user_id=user_id, tenant_id=user_id, kind=kind, workspace_path=str(workspace),
                   input_name=input_name, **{"status": "pending", **fields}))
        db.commit()
    return user_id, job_id


def _value_upload(workspace: Path, upload: Path, overrides: list | None = None) -> tuple[dict, str, dict]:
    user_id, job_id = _job(workspace, input_name=upload.name)
    run = getattr(tasks.generate_pack_task, "run", None)
    args = (job_id, user_id, str(upload), overrides)
    result = run(*args) if run else tasks.generate_pack_task(None, *args)
    assert result["status"] == "success"
    return result, job_id, _headers(user_id)


@pytest.mark.parametrize("fixture", ["ind_as_fixture.json", "gaap_fixture.json"])
def test_the_simulator_starts_from_the_issued_value(tmp_path, fixture):
    upload = tmp_path / fixture
    shutil.copy(FIXTURES / fixture, upload)
    result, job_id, headers = _value_upload(tmp_path, upload)

    response = TestClient(app).post("/api/v1/diagnostics/what-if", headers=headers,
                                    json={"job_id": job_id, "ebitda_margin_uplift_bps": 250})

    assert response.status_code == 200
    body = response.json()
    assert body["baseline"]["implied_share_price"] == result["company"]["fair_value_per_share"]
    assert body["baseline"]["enterprise_value"] == result["company"]["enterprise_value"]
    assert body["simulated"]["enterprise_value"] > body["baseline"]["enterprise_value"]
    assert body["invariants_passed"] is True


def test_the_simulator_keeps_the_valuers_own_assumptions(tmp_path):
    upload = tmp_path / "accounts.csv"
    upload.write_text(FEW_LINES, encoding="utf-8")
    overrides = [{"field": "discount_rate", "value_pct": 14, "reason": "Agreed with the client"}]
    result, _, _ = _value_upload(tmp_path, upload, overrides)
    base = solve_base(load_upload_model(tmp_path))
    assert base["wacc"] == pytest.approx(0.14)
    assert round(base["value_per_share"], 2) == result["company"]["fair_value_per_share"]


def test_missing_lines_stay_missing(tmp_path):
    upload = tmp_path / "accounts.csv"
    upload.write_text(FEW_LINES, encoding="utf-8")
    _, job_id, headers = _value_upload(tmp_path, upload)

    history = load_upload_model(tmp_path)["historicals"]
    for line in ("debt", "receivables", "payables", "net_fixed_assets", "share_capital"):
        assert not any(history[line]), line
    assert not (tmp_path / "engine_config.json").exists()

    body = TestClient(app).get(f"/api/v1/diagnostics/{job_id}", headers=headers).json()
    assert [p["category"] for p in body["pain_points"]] == ["Operating Margins"]
    assert body["pain_points"][0]["client_value"] == 20.0
    assert body["sections_not_available"] == ["Working Capital & CCC", "Capital Allocation"]
    assert body["overall_health_score"] is None
    assert body["alpha_unlock_complete"] is False


def test_debt_is_paid_down_only_from_cash_the_company_has(tmp_path):
    upload = tmp_path / "accounts.csv"
    upload.write_text(FEW_LINES + "Borrowings,90,100\n", encoding="utf-8")
    _value_upload(tmp_path, upload)
    _, applied = solve_what_if(load_upload_model(tmp_path), debt_paydown=50)
    assert applied == {"debt_paydown_amount": 12.0}


@pytest.mark.parametrize("kind", ["file_upload", "live_scrape"])
def test_without_the_saved_inputs_no_other_companys_figures_are_shown(tmp_path, kind):
    user_id, job_id = _job(tmp_path, kind=kind, status="succeeded",
                           result_json=json.dumps({"company": {"name": "Client Ltd", "currency": "INR"}}))
    client, headers = TestClient(app), _headers(user_id)
    assert not (tmp_path / UPLOAD_MODEL_FILE).exists()
    for response in (client.get(f"/api/v1/diagnostics/{job_id}", headers=headers),
                     client.post("/api/v1/diagnostics/what-if", headers=headers, json={"job_id": job_id})):
        assert response.status_code == 409
        assert "no longer stored" in response.json()["detail"]
