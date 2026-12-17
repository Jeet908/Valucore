"""Reports carry a real audit annexure, and anyone can verify a copy on the public page."""
from __future__ import annotations

import base64
import hashlib
import io
import re
import uuid
import zlib
from pathlib import Path

import pytest
from docx import Document
from fastapi.testclient import TestClient

from app import app
from src.exporters.audit_annexure import TITLE, annexure_rows
from src.portal import database
from src.portal.database import AuditLedgerEntry, Job, ReportFingerprint, User, init_database
from src.portal.report_fingerprints import record_report_bytes, record_report_files
from src.portal.word_report import build_word_report
from tests.test_tally_groups import tally_xlsx  # noqa: F401  (fixture)

CERT = "ab" * 32


def _pdf_text(path: str) -> bytes:
    """Concatenate every decompressed content stream: enough to find printed words."""
    raw = Path(path).read_bytes()
    chunks = [raw]
    for stream in re.findall(rb"stream\r?\n(.*?)endstream", raw, re.S):
        data = stream.strip()
        if data.endswith(b"~>"):  # ReportLab wraps Flate data in ASCII85
            data = base64.a85decode(data, adobe=True)
        try:
            chunks.append(zlib.decompress(data))
        except zlib.error:
            continue
    return b"".join(chunks)


def _result(name: str = "Kaveri Foods Pvt Ltd", files: dict | None = None) -> dict:
    return {
        "merkle_root_sha256": CERT,
        "company": {"name": name, "currency": "INR"},
        "accounting_audit": {"is_valid": True, "max_discrepancy": 0.0, "checks": []},
        "audit_annexure": {"source_file": "trial_balance.xlsx", "source_sha256": "cd" * 32,
                           "formula_scan_clean": True, "max_discrepancy": 0.0},
        "_private_files": files or {},
    }


@pytest.fixture
def client():
    init_database()
    return TestClient(app)


def test_no_annexure_without_a_real_certificate():
    assert annexure_rows({"name": "X"}, "1 January 2027") is None
    assert annexure_rows({"name": "X", "merkle_root_sha256": "short"}, "1 January 2027") is None


def test_annexure_states_source_checks_and_ids():
    rows = dict(annexure_rows({"name": "X", "merkle_root_sha256": CERT, "source_file": "tb.xlsx",
                               "source_sha256": "cd" * 32, "max_discrepancy": 0.0,
                               "formula_scan_clean": True}, "1 January 2027"))
    assert rows["Source"] == "Uploaded file: tb.xlsx"
    assert rows["Source fingerprint (SHA-256)"] == "cd" * 32
    assert rows["Balance sheet balances in every year"].startswith("Passed (largest difference 0.00)")
    assert rows["Excel formulas scanned for errors"] == "Passed"
    assert rows["Audit certificate ID (SHA-256)"] == CERT


def test_uploaded_report_pdf_ends_with_the_real_certificate(tally_xlsx, tmp_path):  # noqa: F811
    from src.cli import process_file

    pack = process_file(str(tally_xlsx), output_dir=str(tmp_path),
                        metadata_override={"source_file": "kaveri_tb.xlsx"})
    text = _pdf_text(pack["pdf_path"])
    root = pack["provenance_ledger"].stage_4_merkle_root_sha256
    assert TITLE.encode() in text
    assert root.encode() in text
    assert b"kaveri_tb.xlsx" in text
    assert pack["formula_scan_clean"] is True


def test_pdf_never_prints_a_made_up_fingerprint(tally_xlsx, tmp_path):  # noqa: F811
    from src.cli import process_file

    pack = process_file(str(tally_xlsx), output_dir=str(tmp_path))
    fake = hashlib.sha256(f"{pack['metadata']['name']}_verified".encode()).hexdigest()
    assert fake[:24].encode() not in _pdf_text(pack["pdf_path"])


def test_word_report_ends_with_the_annexure():
    doc = Document(io.BytesIO(build_word_report(_result())))
    text = "\n".join(p.text for p in doc.paragraphs)
    cells = "\n".join(c.text for t in doc.tables for r in t.rows for c in r.cells)
    assert TITLE in text
    assert CERT in cells and "trial_balance.xlsx" in cells


def test_verify_page_is_public(client):
    response = client.get("/verify")
    assert response.status_code == 200
    assert "/static/verify.js" in response.text


def test_a_recorded_file_verifies_and_reveals_no_tenant(client, tmp_path):
    report = tmp_path / "report.pdf"
    report.write_bytes(uuid.uuid4().bytes * 50)
    job_id = str(uuid.uuid4())
    with database.SessionLocal() as db:
        assert record_report_files(db, job_id, _result(files={"pdf_tearsheet": str(report)})) == 1
        # Recording the same bytes twice keeps one row.
        record_report_files(db, job_id, _result(files={"pdf_tearsheet": str(report)}))
        digest = hashlib.sha256(report.read_bytes()).hexdigest()
        assert db.query(ReportFingerprint).filter_by(sha256=digest).count() == 1

    body = client.post("/api/v1/verify/report", json={"sha256": digest}).json()
    assert body["verified"] is True and body["match"] == "file"
    assert body["file_kind"] == "PDF report" and body["company"] == "Kaveri Foods Pvt Ltd"
    assert body["certificate_id"] == CERT and body["checks_passed"] is True
    assert "tenant_id" not in body and "job_id" not in body


def test_working_files_are_not_fingerprinted(tmp_path):
    memo = tmp_path / "memo.md"
    memo.write_text(str(uuid.uuid4()))
    with database.SessionLocal() as db:
        assert record_report_files(db, str(uuid.uuid4()), _result(files={"investment_memo_md": str(memo)})) == 0


def test_word_download_bytes_are_recorded(client):
    content = uuid.uuid4().bytes * 20
    with database.SessionLocal() as db:
        record_report_bytes(db, str(uuid.uuid4()), _result(), "docx_report", content)
    body = client.post("/api/v1/verify/report", json={"sha256": hashlib.sha256(content).hexdigest()}).json()
    assert body["verified"] is True and body["file_kind"] == "Word report"


def test_certificate_id_from_the_ledger_verifies_without_files(client):
    init_database()
    root = hashlib.sha256(uuid.uuid4().bytes).hexdigest()
    with database.SessionLocal() as db:
        user = User(email=f"ledger-{uuid.uuid4().hex[:8]}@example.test")
        db.add(user)
        db.flush()
        job = Job(tenant_id=user.id, user_id=user.id, kind="file_upload", status="succeeded",
                  input_name="tb.xlsx", workspace_path=".", result_json='{"company": {"name": "Ledger Co"}}')
        db.add(job)
        db.flush()
        db.add(AuditLedgerEntry(job_id=job.id, tenant_id=job.tenant_id, merkle_root_sha256=root,
                                stage_1_raw_input_sha256="0" * 64, stage_2_coa_mapping_sha256="0" * 64,
                                stage_3_model_solve_sha256="0" * 64,
                                lineage_manifest_json='{"invariant_status": {"all_passed": true}}'))
        db.commit()
    body = client.post("/api/v1/verify/report", json={"sha256": root.upper()}).json()
    assert body == {**body, "verified": True, "match": "certificate", "company": "Ledger Co", "checks_passed": True}


def test_unknown_and_malformed_fingerprints(client):
    assert client.post("/api/v1/verify/report", json={"sha256": "0" * 64}).json() == {"verified": False}
    assert client.post("/api/v1/verify/report", json={"sha256": "z" * 64}).status_code == 400
    assert client.post("/api/v1/verify/report", json={"sha256": "abc"}).status_code == 422
