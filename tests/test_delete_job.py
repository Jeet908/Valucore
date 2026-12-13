"""Deleting a valuation: hidden from history, files erased, usage and audit ledger kept."""
import json

from fastapi.testclient import TestClient

from app import app
from src.portal import database, jobs
from src.portal.database import AuditLedgerEntry, Job
from src.portal.plans import monthly_usage
from tests.test_saas_access import client, register_and_sign_in  # noqa: F401  (fixture)


def _make_job(tenant_id: str, user_id: str, status: str = "succeeded") -> tuple[str, object]:
    workspace = jobs.DATA_DIR / "accounts" / user_id / "jobs" / "w1"
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / "memo.md").write_text("memo", encoding="utf-8")
    result = {"company": {"name": "Sample"}, "files": {"investment_memo_md": "/x"}}
    with database.SessionLocal() as db:
        job = Job(tenant_id=tenant_id, user_id=user_id, kind="file_upload", status=status,
                  workspace_path=str(workspace), result_json=json.dumps(result), input_name="tally.csv")
        db.add(job)
        db.flush()
        db.add(AuditLedgerEntry(job_id=job.id, tenant_id=tenant_id, merkle_root_sha256="a" * 64,
                                stage_1_raw_input_sha256="b" * 64, stage_2_coa_mapping_sha256="c" * 64,
                                stage_3_model_solve_sha256="d" * 64, lineage_manifest_json="{}"))
        db.commit()
        return job.id, workspace


def test_delete_hides_job_erases_files_and_keeps_usage_and_ledger(client):  # noqa: F811
    csrf, user_id = register_and_sign_in(client, "del@example.com")
    job_id, workspace = _make_job(user_id, user_id)
    with database.SessionLocal() as db:
        used_before = monthly_usage(db, user_id)

    response = client.delete(f"/api/v1/jobs/{job_id}", headers={"X-CSRF-Token": csrf})

    assert response.status_code == 200, response.text
    assert response.json() == {"job_id": job_id, "deleted": True}
    assert client.get("/api/v1/jobs").json()["jobs"] == []
    assert client.get(f"/api/v1/jobs/{job_id}").status_code == 404
    assert client.get(f"/api/v1/jobs/{job_id}/files/investment_memo_md").status_code == 404
    assert not workspace.exists()
    with database.SessionLocal() as db:
        job = db.get(Job, job_id)
        assert job.deleted_at is not None and job.result_json is None and job.input_name is None
        assert monthly_usage(db, user_id) == used_before
        assert db.query(AuditLedgerEntry).filter_by(job_id=job_id).count() == 1
    assert client.delete(f"/api/v1/jobs/{job_id}", headers={"X-CSRF-Token": csrf}).status_code == 404


def test_delete_needs_csrf(client):  # noqa: F811
    _, user_id = register_and_sign_in(client, "csrf@example.com")
    job_id, _ = _make_job(user_id, user_id)
    assert client.delete(f"/api/v1/jobs/{job_id}").status_code == 403
    assert len(client.get("/api/v1/jobs").json()["jobs"]) == 1


def test_cannot_delete_another_accounts_job(client):  # noqa: F811
    _, owner_id = register_and_sign_in(client, "owner@example.com")
    job_id, workspace = _make_job(owner_id, owner_id)
    other = TestClient(app)
    o_csrf, _ = register_and_sign_in(other, "other@example.com")
    assert other.delete(f"/api/v1/jobs/{job_id}", headers={"X-CSRF-Token": o_csrf}).status_code == 404
    assert workspace.exists()
    other.close()


def test_running_job_cannot_be_deleted(client):  # noqa: F811
    csrf, user_id = register_and_sign_in(client, "run@example.com")
    job_id, _ = _make_job(user_id, user_id, status="running")
    assert client.delete(f"/api/v1/jobs/{job_id}", headers={"X-CSRF-Token": csrf}).status_code == 409


def test_workspace_outside_data_dir_is_not_removed(client, tmp_path):  # noqa: F811
    csrf, user_id = register_and_sign_in(client, "safe@example.com")
    job_id, _ = _make_job(user_id, user_id)
    outside = tmp_path / "outside"
    outside.mkdir()
    with database.SessionLocal() as db:
        db.get(Job, job_id).workspace_path = str(outside)
        db.commit()
    assert client.delete(f"/api/v1/jobs/{job_id}", headers={"X-CSRF-Token": csrf}).status_code == 200
    assert outside.exists()
