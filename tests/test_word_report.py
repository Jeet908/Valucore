"""Editable Word valuation report: content and download access."""
from __future__ import annotations

import io
import json
import uuid

from docx import Document
from fastapi.testclient import TestClient

from app import app
from src.portal import database
from src.portal.database import Job, User, create_api_key, init_database
from src.portal.word_report import DOCX_MEDIA_TYPE, build_word_report, report_filename

RESULT = {
    "merkle_root_sha256": "9f2c" * 16,
    "company": {
        "name": "Kaveri Foods Pvt Ltd",
        "ticker": "KAVERI",
        "exchange": "Private",
        "industry": "Consumer & Food Processing",
        "currency": "INR",
        "is_public": False,
        "current_market_price": 120.0,
        "fair_value_per_share": 150.0,
        "wacc": 13.4,
        "enterprise_value": 5200.0,
        "equity_value": 4820.5,
    },
    "accounting_audit": {
        "is_valid": True,
        "overall_status": "PASS",
        "max_discrepancy": 0.0,
        "checks": [{"name": "Balance sheet balances", "passed": True, "max_discrepancy": 0.0}],
    },
    "monte_carlo": {"pct_10": 110.0, "pct_25": 130.0, "pct_75": 165.0, "pct_90": 182.0},
}


def _text(docx_bytes: bytes) -> str:
    doc = Document(io.BytesIO(docx_bytes))
    parts = [p.text for p in doc.paragraphs]
    for table in doc.tables:
        parts.extend(cell.text for row in table.rows for cell in row.cells)
    return "\n".join(parts)


def test_report_states_engine_figures_and_leaves_valuer_fields_open():
    text = _text(build_word_report(RESULT))

    assert "Kaveri Foods Pvt Ltd" in text
    assert "INR 4,820.50 Cr" in text  # equity value, in crore like the app
    assert "INR 5,200.00 Cr" in text  # enterprise value
    assert "13.40%" in text  # WACC
    assert "INR 150.00" in text  # value per share
    assert "25.00% above market" in text
    assert "INR 110.00" in text  # 10th percentile
    assert "Passed" in text
    assert RESULT["merkle_root_sha256"] in text
    # The engine never invents client, purpose or valuation date: the valuer fills them in.
    assert "[client name and address]" in text
    assert "[e.g. fundraise, ESOP, internal decision]" in text
    assert "Registration number" in text


def test_report_handles_missing_market_price_and_range():
    sparse = {"company": {"name": "Unlisted Co", "currency": "INR", "equity_value": 10.0}}
    text = _text(build_word_report(sparse))
    assert "Unlisted Co" in text
    assert "above market" not in text and "below market" not in text
    assert "Range of value" not in text


def test_non_inr_values_are_in_billions_unless_unit_given():
    usd = build_word_report({"company": {"name": "Apple", "currency": "USD", "enterprise_value": 2252.53}})
    assert "USD 2,252.53 B" in _text(usd)
    explicit = build_word_report({"company": {"name": "X", "currency": "USD", "unit": "M", "equity_value": 12.0}})
    assert "USD 12.00 M" in _text(explicit)


def test_purpose_versions_name_the_rule_and_add_a_checklist():
    from src.portal.report_purposes import PURPOSES

    general = _text(build_word_report(RESULT, purpose=PURPOSES["general"]))
    assert "Regulatory points" in general and "Rule 11UA sets out" not in general

    rule = _text(build_word_report(RESULT, purpose=PURPOSES["rule_11ua"]))
    assert "Valuation Report under Rule 11UA of the Income-tax Rules, 1962" in rule
    assert "Fair market value of unquoted equity shares under Rule 11UA" in rule
    assert "☐ Signatory's eligibility to issue this report is confirmed" in rule
    assert "not legal advice" in rule

    fema = _text(build_word_report(RESULT, purpose=PURPOSES["fema"]))
    assert "FEMA (Non-debt Instruments) Rules, 2019" in fema
    assert "arm's length" in fema

    act = _text(build_word_report(RESULT, purpose=PURPOSES["companies_act"]))
    assert "Section 247 of the Companies Act, 2013" in act
    assert "registered valuer" in act


def test_unknown_purpose_falls_back_to_general():
    from src.portal.report_purposes import get_purpose

    assert get_purpose("nonsense").key == "general"
    assert get_purpose(" FEMA ").key == "fema"


def test_filename_is_safe():
    assert report_filename({"company": {"ticker": "../evil\"name"}}) == "evilname_Valuation_Report_DRAFT.docx"


def _seed(tenant_id: str) -> tuple[str, str]:
    job_id = f"job-docx-{uuid.uuid4()}"
    with database.SessionLocal() as session:
        user = User(id=f"user-{uuid.uuid4()}", email=f"valuer_{uuid.uuid4()}@firm.in", org_id=tenant_id, email_verified=True)
        session.add(user)
        session.flush()
        session.add(Job(id=job_id, tenant_id=tenant_id, user_id=user.id, kind="valuation",
                        workspace_path="/tmp", status="succeeded", result_json=json.dumps(RESULT)))
        _, secret = create_api_key(session, tenant_id=tenant_id, name="docx", scopes=["model:read"], rate_limit_per_min=60)
        session.commit()
    return job_id, secret


def test_download_returns_docx_only_to_the_owning_tenant():
    init_database()
    client = TestClient(app)
    job_id, secret = _seed(f"tenant-docx-{uuid.uuid4()}")
    _, other_secret = _seed(f"tenant-other-{uuid.uuid4()}")

    response = client.get(f"/api/v1/jobs/{job_id}/report.docx", headers={"X-API-Key": secret})
    assert response.status_code == 200
    assert response.headers["content-type"] == DOCX_MEDIA_TYPE
    assert "KAVERI_Valuation_Report_DRAFT.docx" in response.headers["content-disposition"]
    assert "Kaveri Foods Pvt Ltd" in _text(response.content)

    fema = client.get(f"/api/v1/jobs/{job_id}/report.docx?purpose=fema", headers={"X-API-Key": secret})
    assert fema.status_code == 200
    assert "KAVERI_FEMA_Valuation_Report_DRAFT.docx" in fema.headers["content-disposition"]
    assert "FEMA (Non-debt Instruments) Rules, 2019" in _text(fema.content)

    bad = client.get(f"/api/v1/jobs/{job_id}/report.docx?purpose=../../etc", headers={"X-API-Key": secret})
    assert bad.status_code == 422

    foreign = client.get(f"/api/v1/jobs/{job_id}/report.docx", headers={"X-API-Key": other_secret})
    assert foreign.status_code == 404
