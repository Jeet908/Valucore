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


def test_unknown_source_is_never_called_filings():
    rows = dict(annexure_rows({"name": "X", "merkle_root_sha256": CERT}, "1 January 2027"))
    assert rows["Source"] == "Not recorded"
    rows = dict(annexure_rows({"name": "X", "merkle_root_sha256": CERT,
                               "source_label": "Tally ERP trial balance"}, "1 January 2027"))
    assert rows["Source"] == "Tally ERP trial balance"


def test_unreadable_source_is_not_given_a_fingerprint():
    rows = dict(annexure_rows({"name": "X", "merkle_root_sha256": CERT, "source_file": "tb.xlsx",
                               "source_sha256": "cd" * 32, "source_hash_unavailable": True}, "1 January 2027"))
    assert rows["Source fingerprint (SHA-256)"].startswith("Not available")


def test_a_duplicate_file_only_skips_itself(tmp_path, monkeypatch):
    shared = tmp_path / "shared.xlsx"
    shared.write_bytes(uuid.uuid4().bytes * 10)
    own = tmp_path / "own.pdf"
    own.write_bytes(uuid.uuid4().bytes * 10)
    with database.SessionLocal() as db:
        record_report_files(db, str(uuid.uuid4()), _result(files={"xlsx_model": str(shared)}))
    with database.SessionLocal() as db:
        # The race: a parallel job stored the shared file after this job's existence check.
        from src.portal import report_fingerprints as rf
        monkeypatch.setattr(rf, "_already_recorded", lambda *_: False)
        stored = rf.record_report_files(db, str(uuid.uuid4()),
                                        _result(files={"xlsx_model": str(shared), "pdf_tearsheet": str(own)}))
    assert stored == 1
    with database.SessionLocal() as db:
        assert db.query(ReportFingerprint).filter_by(sha256=hashlib.sha256(own.read_bytes()).hexdigest()).count() == 1


def test_a_failed_fingerprint_write_does_not_raise(monkeypatch):
    from sqlalchemy.exc import OperationalError

    with database.SessionLocal() as db:
        monkeypatch.setattr(db, "commit", lambda: (_ for _ in ()).throw(OperationalError("x", {}, Exception("locked"))))
        record_report_bytes(db, str(uuid.uuid4()), _result(), "docx_report", uuid.uuid4().bytes)


def test_a_shared_certificate_id_names_no_company(client, tmp_path):
    cert = hashlib.sha256(uuid.uuid4().bytes).hexdigest()
    with database.SessionLocal() as db:
        for name in ("Alpha Ltd", "Beta Ltd"):
            record_report_bytes(db, str(uuid.uuid4()), {**_result(name), "merkle_root_sha256": cert},
                                "docx_report", uuid.uuid4().bytes)
    body = client.post("/api/v1/verify/report", json={"sha256": cert}).json()
    assert body["verified"] is True and body["match"] == "certificate" and body["company"] is None


def test_lookup_budget_ignores_client_chosen_forwarded_addresses(monkeypatch):
    from starlette.requests import Request

    from src.portal.verify_routes import _visitor

    monkeypatch.delenv("TRUST_CLOUDFLARE", raising=False)
    monkeypatch.setenv("RENDER", "true")

    def request(xff):
        headers = [(b"x-forwarded-for", xff.encode())] if xff else []
        return Request({"type": "http", "headers": headers, "client": ("10.0.0.9", 1)})

    assert _visitor(request("1.1.1.1, 203.0.113.7")) == "203.0.113.7"
    assert _visitor(request("9.9.9.9, 203.0.113.7")) == "203.0.113.7"
    assert _visitor(request("")) == "10.0.0.9"


def test_without_a_platform_proxy_forwarded_headers_are_ignored(monkeypatch):
    from starlette.requests import Request

    from src.portal.verify_routes import _visitor
    from src.runtime_config import PLATFORM_MARKERS

    monkeypatch.delenv("TRUST_CLOUDFLARE", raising=False)
    for name in PLATFORM_MARKERS:
        monkeypatch.delenv(name, raising=False)
    scope = {"type": "http", "headers": [(b"x-forwarded-for", b"1.2.3.4")], "client": ("10.0.0.9", 1)}
    assert _visitor(Request(scope)) == "10.0.0.9"


def test_fetched_sources_are_named_from_the_fetcher():
    from src.exporters.audit_annexure import source_label_for

    assert source_label_for({"data_source": "Firm disclosures", "data_tier": "Tier 2"}) == "Firm disclosures (Tier 2)"
    assert source_label_for({"data_tier": "Tier 2"}) == ""


def test_a_failed_insert_does_not_raise(monkeypatch):
    from sqlalchemy.exc import OperationalError

    from src.portal import report_fingerprints as rf

    def locked(*_, **__):
        raise OperationalError("insert", {}, Exception("database is locked"))

    monkeypatch.setattr(rf, "_already_recorded", locked)
    with database.SessionLocal() as db:
        rf.record_report_bytes(db, str(uuid.uuid4()), _result(), "docx_report", uuid.uuid4().bytes)
        assert rf.record_report_files(db, str(uuid.uuid4()), _result()) == 0


def test_a_certificate_split_across_both_records_names_no_company(client):
    cert = hashlib.sha256(uuid.uuid4().bytes).hexdigest()
    with database.SessionLocal() as db:
        record_report_bytes(db, str(uuid.uuid4()), {**_result("Alpha Ltd"), "merkle_root_sha256": cert},
                            "docx_report", uuid.uuid4().bytes)
        user = User(email=f"split-{uuid.uuid4().hex[:8]}@example.test")
        db.add(user)
        db.flush()
        job = Job(tenant_id=user.id, user_id=user.id, kind="file_upload", status="succeeded",
                  input_name="tb.xlsx", workspace_path=".", result_json='{"company": {"name": "Beta Ltd"}}')
        db.add(job)
        db.flush()
        db.add(AuditLedgerEntry(job_id=job.id, tenant_id=user.id, merkle_root_sha256=cert,
                                stage_1_raw_input_sha256="0" * 64, stage_2_coa_mapping_sha256="0" * 64,
                                stage_3_model_solve_sha256="0" * 64,
                                lineage_manifest_json='{"invariant_status": {"all_passed": false}}'))
        db.commit()
    body = client.post("/api/v1/verify/report", json={"sha256": cert}).json()
    assert body["verified"] is True and body["company"] is None and body["checks_passed"] is False


def test_cloudflare_mode_without_its_header_ignores_forwarded_addresses(monkeypatch):
    from starlette.requests import Request

    from src.portal.verify_routes import _visitor
    from src.runtime_config import PLATFORM_MARKERS

    monkeypatch.setenv("TRUST_CLOUDFLARE", "1")
    for name in PLATFORM_MARKERS:
        monkeypatch.delenv(name, raising=False)
    scope = {"type": "http", "headers": [(b"x-forwarded-for", b"1.2.3.4")], "client": ("10.0.0.9", 1)}
    assert _visitor(Request(scope)) == "10.0.0.9"
    scope["headers"].append((b"cf-connecting-ip", b"198.51.100.4"))
    assert _visitor(Request(scope)) == "198.51.100.4"


def test_an_error_during_the_insert_itself_does_not_raise(monkeypatch):
    from sqlalchemy.exc import OperationalError

    content = uuid.uuid4().bytes * 8

    def locked():
        raise OperationalError("INSERT INTO report_fingerprints", {}, Exception("database is locked"))

    with database.SessionLocal() as db:
        monkeypatch.setattr(db, "begin_nested", locked)
        record_report_bytes(db, str(uuid.uuid4()), _result(), "docx_report", content)
    with database.SessionLocal() as db:
        assert db.query(ReportFingerprint).filter_by(sha256=hashlib.sha256(content).hexdigest()).count() == 0


def test_offline_reports_do_not_promise_an_online_check():
    rows = dict(annexure_rows({"name": "X", "merkle_root_sha256": CERT}, "1 January 2027"))
    assert "not registered for online checks" in rows["How to check a copy"]
    rows = dict(annexure_rows({"name": "X", "merkle_root_sha256": CERT, "registered_online": True}, "1 January 2027"))
    assert "/verify" in rows["How to check a copy"] and "unchanged" in rows["How to check a copy"]


def test_fingerprints_commit_with_the_job_success(tmp_path):
    from src.workers.tasks import _update_job_status

    report = tmp_path / "pack.pdf"
    report.write_bytes(uuid.uuid4().bytes * 30)
    with database.SessionLocal() as db:
        user = User(email=f"done-{uuid.uuid4().hex[:8]}@example.test")
        db.add(user)
        db.flush()
        job = Job(tenant_id=user.id, user_id=user.id, kind="file_upload", status="running",
                  input_name="tb.xlsx", workspace_path=str(tmp_path))
        db.add(job)
        db.commit()
        job_id = job.id
    _update_job_status(job_id, status="succeeded", result=_result(files={"pdf_tearsheet": str(report)}))
    with database.SessionLocal() as db:
        assert db.get(Job, job_id).status == "succeeded"
        row = db.query(ReportFingerprint).filter_by(sha256=hashlib.sha256(report.read_bytes()).hexdigest()).one()
        assert row.job_id == job_id


def test_a_failed_job_registers_no_files(tmp_path):
    from src.workers.tasks import _update_job_status

    report = tmp_path / "half.pdf"
    report.write_bytes(uuid.uuid4().bytes * 30)
    with database.SessionLocal() as db:
        user = User(email=f"fail-{uuid.uuid4().hex[:8]}@example.test")
        db.add(user)
        db.flush()
        job = Job(tenant_id=user.id, user_id=user.id, kind="file_upload", status="running",
                  input_name="tb.xlsx", workspace_path=str(tmp_path))
        db.add(job)
        db.commit()
        job_id = job.id
    _update_job_status(job_id, status="failed", result=_result(files={"pdf_tearsheet": str(report)}),
                       error_code="X")
    with database.SessionLocal() as db:
        assert db.query(ReportFingerprint).filter_by(job_id=job_id).count() == 0


def test_denied_lookups_are_not_stored_in_redis(monkeypatch):
    from src.portal import dependencies

    class FakeRedis:
        def __init__(self):
            self.members = {}

        def pipeline(self):
            outer = self

            class Pipe:
                def __init__(self):
                    self.ops = []

                def zremrangebyscore(self, *a):
                    self.ops.append(None)

                def zadd(self, key, mapping):
                    outer.members.update(mapping)
                    self.ops.append(None)

                def zcard(self, key):
                    self.ops.append(len(outer.members))

                def expire(self, *a):
                    self.ops.append(None)

                def execute(self):
                    return self.ops

            return Pipe()

        def zrem(self, key, member):
            outer_members = self.members
            outer_members.pop(member, None)

    fake = FakeRedis()
    monkeypatch.setattr(dependencies, "_get_redis_rate_limiter", lambda: fake)
    results = [dependencies._allow_guest_ip("verify:203.0.113.9", limit=3, window_sec=600) for _ in range(20)]
    assert results.count(True) == 3
    assert len(fake.members) == 3


def test_erp_sample_result_has_no_invented_figures():
    source = Path(__file__).resolve().parents[1].joinpath("src/workers/erp_sync_tasks.py").read_text(encoding="utf-8")
    for invented in ("74.2", '"roe": 19.8', "2460, 2040", "1850.0", "1620.0"):
        assert invented not in source


def test_one_unreadable_file_does_not_stop_the_others(tmp_path, monkeypatch):
    from src.portal import report_fingerprints as rf

    bad = tmp_path / "model.xlsx"
    bad.write_bytes(b"x")
    good = tmp_path / "report.pdf"
    good.write_bytes(uuid.uuid4().bytes * 12)
    real = rf.sha256_of_file

    def flaky(path):
        if path.name == "model.xlsx":
            raise OSError("locked by another process")
        return real(path)

    monkeypatch.setattr(rf, "sha256_of_file", flaky)
    with database.SessionLocal() as db:
        stored = rf.record_report_files(db, str(uuid.uuid4()),
                                        _result(files={"xlsx_model": str(bad), "pdf_tearsheet": str(good)}))
    assert stored == 1


def test_a_failed_cleanup_keeps_the_denial(monkeypatch):
    from src.portal import dependencies

    class FullRedis:
        def pipeline(self):
            class Pipe:
                def zremrangebyscore(self, *a): pass
                def zadd(self, *a): pass
                def zcard(self, *a): pass
                def expire(self, *a): pass
                def execute(self): return [None, None, 99, None]
            return Pipe()

        def zrem(self, *a):
            raise ConnectionError("redis went away")

    monkeypatch.setattr(dependencies, "_get_redis_rate_limiter", lambda: FullRedis())
    assert dependencies._allow_guest_ip("verify:203.0.113.50", limit=3, window_sec=600) is False


def test_fly_uses_its_client_header_not_the_last_hop(monkeypatch):
    from src.runtime_config import PLATFORM_MARKERS, client_ip

    monkeypatch.delenv("TRUST_CLOUDFLARE", raising=False)
    for name in PLATFORM_MARKERS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("FLY_APP_NAME", "valucore")
    headers = {"x-forwarded-for": "198.51.100.7, 172.16.0.2", "fly-client-ip": "198.51.100.7"}
    assert client_ip(headers, "peer") == "198.51.100.7"
    assert client_ip({"x-forwarded-for": "1.1.1.1, 172.16.0.2"}, "peer") == "peer"


def test_an_error_while_flushing_the_insert_does_not_raise():
    from sqlalchemy import event
    from sqlalchemy.exc import OperationalError

    content = uuid.uuid4().bytes * 9
    reached = []

    def fail_insert(mapper, connection, target):
        reached.append(target.sha256)
        raise OperationalError("INSERT INTO report_fingerprints", {}, Exception("database is locked"))

    event.listen(ReportFingerprint, "before_insert", fail_insert)
    try:
        with database.SessionLocal() as db:
            record_report_bytes(db, str(uuid.uuid4()), _result(), "docx_report", content)
    finally:
        event.remove(ReportFingerprint, "before_insert", fail_insert)
    digest = hashlib.sha256(content).hexdigest()
    assert reached == [digest]  # the insert itself was attempted and failed
    with database.SessionLocal() as db:
        assert db.query(ReportFingerprint).filter_by(sha256=digest).count() == 0


def test_the_server_does_not_let_a_local_caller_rewrite_its_address():
    """End to end through Uvicorn with the app's own settings: X-Forwarded-For from a
    local caller must not become request.client."""
    import socket
    import threading
    import time
    import urllib.request

    import uvicorn

    from app import server_options

    seen = []

    async def echo(scope, receive, send):
        if scope["type"] != "http":
            return
        seen.append(scope["client"][0])
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    options = {**server_options(), "host": "127.0.0.1"}
    server = uvicorn.Server(uvicorn.Config(echo, port=port, log_level="error", **options))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.05)
        request = urllib.request.Request(f"http://127.0.0.1:{port}/", headers={"X-Forwarded-For": "203.0.113.99"})
        assert urllib.request.urlopen(request, timeout=5).read() == b"ok"
    finally:
        server.should_exit = True
        thread.join(timeout=5)
    assert seen == ["127.0.0.1"]


def test_a_file_that_cannot_be_checked_only_skips_itself(tmp_path, monkeypatch):
    from src.portal import report_fingerprints as rf

    good = tmp_path / "report.pdf"
    good.write_bytes(uuid.uuid4().bytes * 12)
    real_is_file = Path.is_file

    def is_file(self):
        if self.name == "hidden.xlsx":
            raise PermissionError("parent folder not searchable")
        return real_is_file(self)

    monkeypatch.setattr(Path, "is_file", is_file)
    with database.SessionLocal() as db:
        stored = rf.record_report_files(db, str(uuid.uuid4()), _result(
            files={"xlsx_model": str(tmp_path / "hidden.xlsx"), "pdf_tearsheet": str(good)}))
    assert stored == 1


def test_a_deleted_job_gains_no_fingerprints_if_it_reruns(tmp_path):
    from src.portal.database import utc_now
    from src.workers.tasks import _update_job_status

    report = tmp_path / "late.pdf"
    report.write_bytes(uuid.uuid4().bytes * 30)
    with database.SessionLocal() as db:
        user = User(email=f"gone-{uuid.uuid4().hex[:8]}@example.test")
        db.add(user)
        db.flush()
        job = Job(tenant_id=user.id, user_id=user.id, kind="file_upload", status="running",
                  input_name="tb.xlsx", workspace_path=str(tmp_path), deleted_at=utc_now())
        db.add(job)
        db.commit()
        job_id = job.id
    _update_job_status(job_id, status="succeeded", result=_result(files={"pdf_tearsheet": str(report)}))
    with database.SessionLocal() as db:
        assert db.query(ReportFingerprint).filter_by(job_id=job_id).count() == 0


def test_erp_sample_passes_its_real_verdict():
    source = Path(__file__).resolve().parents[1].joinpath("src/workers/erp_sync_tasks.py").read_text(encoding="utf-8")
    assert 'result["company"]["name"], True, pack' not in source
