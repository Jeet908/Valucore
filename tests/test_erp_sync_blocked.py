"""A real ERP sync must not issue a valuation built on built-in sample figures."""
from __future__ import annotations

import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from src.erp import ERP_ADAPTERS
from src.erp.base import LedgerNotRead
from src.portal import database, erp_routes
from src.portal.database import ERPConnection, Job, encrypt_token, init_database
from src.workers import erp_sync_tasks as erp


def _connect(provider: str) -> tuple[str, str]:
    init_database()
    tenant_id = f"tenant-blocked-{uuid.uuid4()}"
    with database.SessionLocal() as session:
        conn = ERPConnection(tenant_id=tenant_id, provider=provider, org_name="Real Customer Ltd",
                             encrypted_access_token=encrypt_token("token"), status="connected")
        session.add(conn)
        session.commit()
        return tenant_id, conn.id


def _assert_nothing_issued(tenant_id: str, conn_id: str) -> None:
    with database.SessionLocal() as session:
        assert session.query(Job).filter(Job.tenant_id == tenant_id).count() == 0
        assert session.get(ERPConnection, conn_id).last_synced_at is None


@pytest.fixture
def sent_emails(monkeypatch):
    sent = []
    monkeypatch.setattr(erp, "send_monthly_board_pack_email", lambda **kwargs: sent.append(kwargs))
    return sent


@pytest.mark.parametrize("provider", sorted(ERP_ADAPTERS))
def test_a_real_sync_is_refused_and_issues_nothing(provider, tmp_path, sent_emails):
    tenant_id, conn_id = _connect(provider)
    with pytest.raises(LedgerNotRead):
        erp.execute_erp_connection_sync(conn_id, output_root=tmp_path)
    _assert_nothing_issued(tenant_id, conn_id)
    assert list(tmp_path.iterdir()) == [] and sent_emails == []


def test_the_monthly_run_skips_the_connection_and_sends_no_email(sent_emails):
    tenant_id, conn_id = _connect("xero")
    result = erp.monthly_erp_board_pack_sync_task()
    assert result["synced_count"] == 0
    assert conn_id in result["skipped_connection_ids"]
    _assert_nothing_issued(tenant_id, conn_id)
    assert sent_emails == []


def test_the_sync_route_tells_the_user_why(monkeypatch):
    tenant_id, conn_id = _connect("quickbooks")
    monkeypatch.setattr(erp_routes, "check_csrf", lambda request: None)
    monkeypatch.setattr(erp_routes, "require_plan_feature", lambda *args: None)
    with database.SessionLocal() as db, pytest.raises(HTTPException) as caught:
        erp_routes.trigger_erp_sync(conn_id, request=None, user=SimpleNamespace(tenant_id=tenant_id), db=db)
    assert caught.value.status_code == 409
    assert "upload" in caught.value.detail.lower()


def test_the_labelled_sample_demo_still_runs(tmp_path):
    init_database()
    tenant_id, job_id = f"tenant-demo-{uuid.uuid4()}", str(uuid.uuid4())
    with database.SessionLocal() as db:
        db.add(database.User(id=tenant_id, email=f"{tenant_id}@example.com", org_id=tenant_id))
        db.commit()
        db.add(Job(id=job_id, user_id=tenant_id, tenant_id=tenant_id, kind="erp_sync", status="pending",
                   workspace_path=str(tmp_path), input_name="tally_demo"))
        db.commit()
    erp.execute_erp_sample_demo("tally", job_id, tenant_id, tmp_path)
    with database.SessionLocal() as db:
        assert db.get(Job, job_id).status == "succeeded"


def test_no_page_or_plan_sells_a_sync_that_is_blocked():
    portal = Path(__file__).resolve().parents[1] / "src" / "portal"
    names = ("index.html", "pricing.html", "landing.html", "plans.py", "billing.py")
    text = "\n".join((portal / name).read_text(encoding="utf-8") for name in names).lower()
    for promise in ("monthly board packs from", "xero sync", "erp sync", "read-only sync from", "xero read-only",
                    "erp connector"):
        assert promise not in text, promise


def test_the_page_is_told_not_to_offer_a_connection():
    init_database()
    with database.SessionLocal() as db:
        providers = erp_routes.list_providers(user=SimpleNamespace(tenant_id=f"tenant-{uuid.uuid4()}"), db=db)["providers"]
    assert len(providers) == len(ERP_ADAPTERS)
    assert not any(provider["sync_available"] for provider in providers)
