"""The app follows its configured address, and an address it has moved from forwards its pages."""
from __future__ import annotations

import inspect
import shutil
import subprocess
import uuid
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import app
from src.erp.netsuite_adapter import NetSuiteAdapter
from src.erp.quickbooks_adapter import QuickBooksAdapter
from src.erp.xero_adapter import XeroAdapter
from src.erp.zoho_adapter import ZohoBooksAdapter
from src.portal import database
from src.portal.database import Subscription, User, utc_now
from src.workers import revenue_ops

ROOT = Path(__file__).resolve().parent.parent
OLD = "old.example"
NEW = "https://new.example"


@pytest.fixture
def moved(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """The app after a move: it lives at NEW and still answers at OLD."""
    monkeypatch.setenv("PUBLIC_APP_URL", NEW)
    monkeypatch.setenv("OLD_APP_HOSTS", OLD)
    return TestClient(app, base_url=f"https://{OLD}", follow_redirects=False)


@pytest.mark.parametrize("path", [
    "/", "/app", "/verify", "/pricing", "/tools/dcf-calculator", "/terms",
    "/app?verify_email=abc", "/?reset_password=a%2Bb&x=1", "/indices/a%3Fb",
])
def test_an_old_link_opens_the_same_page_at_the_new_address(moved: TestClient, path: str) -> None:
    answer = moved.get(path)
    assert answer.status_code == 307
    assert answer.headers["location"] == f"{NEW}{path}"


@pytest.mark.parametrize("path", ["/api/v1/health", "/api/v1/billing/plans", "/static/verify.js"])
def test_programs_that_use_the_old_address_keep_working_there(moved: TestClient, path: str) -> None:
    assert moved.get(path).status_code == 200


def test_only_reading_a_page_is_forwarded(moved: TestClient) -> None:
    assert "location" not in moved.post("/app").headers


def test_the_new_address_is_never_forwarded(moved: TestClient) -> None:
    assert TestClient(app, base_url=NEW, follow_redirects=False).get("/pricing").status_code == 200


def test_listing_the_current_address_as_old_does_not_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PUBLIC_APP_URL", NEW)
    monkeypatch.setenv("OLD_APP_HOSTS", "new.example")
    assert TestClient(app, base_url=NEW, follow_redirects=False).get("/pricing").status_code == 200


def test_nothing_is_forwarded_until_an_old_address_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PUBLIC_APP_URL", NEW)
    monkeypatch.delenv("OLD_APP_HOSTS", raising=False)
    assert TestClient(app, base_url=f"https://{OLD}", follow_redirects=False).get("/pricing").status_code == 200


@pytest.mark.parametrize("written", [f"https://{OLD}/", f" {OLD.upper()} , other.example", f"{OLD}:443"])
def test_an_old_address_may_be_written_as_people_write_it(moved: TestClient, monkeypatch: pytest.MonkeyPatch, written: str) -> None:
    monkeypatch.setenv("OLD_APP_HOSTS", written)
    assert moved.get("/pricing").headers["location"] == f"{NEW}/pricing"


def test_a_crafted_path_cannot_send_visitors_to_another_site(moved: TestClient) -> None:
    location = moved.get(f"https://{OLD}//evil.example/%0d%0aSet-Cookie:x").headers["location"]
    assert location.startswith(f"{NEW}//evil.example/")
    assert "\r" not in location and "\n" not in location


def test_old_links_survive_the_origin_lock(moved: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """With the lock on, the old address answers 404 to everything else, but reports already sent link to it."""
    monkeypatch.setenv("ORIGIN_AUTH_SECRET", "test-lock-value")
    assert moved.get("/verify").headers["location"] == f"{NEW}/verify"
    assert moved.get("/api/v1/billing/plans").status_code == 404


@pytest.mark.parametrize("adapter, setting, name", [
    (XeroAdapter, "XERO_REDIRECT_URI", "xero"),
    (QuickBooksAdapter, "QBO_REDIRECT_URI", "quickbooks"),
    (ZohoBooksAdapter, "ZOHO_REDIRECT_URI", "zoho"),
    (NetSuiteAdapter, "NETSUITE_REDIRECT_URI", "netsuite"),
])
def test_accounting_systems_send_people_back_to_this_app(monkeypatch: pytest.MonkeyPatch, adapter: type, setting: str, name: str) -> None:
    from urllib.parse import parse_qs, urlsplit

    monkeypatch.setenv("PUBLIC_APP_URL", NEW)
    monkeypatch.delenv(setting, raising=False)
    asked = parse_qs(urlsplit(adapter().get_authorize_url(state="s")).query)
    assert asked["redirect_uri"] == [f"{NEW}/api/v1/erp/{name}/callback"]


def test_payment_reminders_link_to_the_configured_address(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PUBLIC_APP_URL", f"{NEW}/")
    bodies: dict[str, str] = {}
    monkeypatch.setattr(revenue_ops, "email_delivery_configured", lambda: True)
    monkeypatch.setattr(revenue_ops, "send_email", lambda to, _subject, body, **_: bodies.update({to: body}))
    email = f"late_{uuid.uuid4().hex[:8]}@example.com"
    with database.SessionLocal() as db:
        user = User(id=str(uuid.uuid4()), email=email, email_verified=True)
        db.add(user)
        db.flush()
        db.add(Subscription(user_id=user.id, tenant_id=user.id, provider="stripe", plan_key="pro", status="past_due",
                            current_period_end=utc_now() - timedelta(days=1)))
        db.commit()
        revenue_ops.run_trial_expiry_and_dunning_cycle(db)
    assert bodies[email].count("https://") == 1 and f"{NEW}/app" in bodies[email]


def test_outreach_drafts_use_the_configured_address(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from src.gtm.gtm_agents import ProofAssetAgent, run_gtm_pipeline

    monkeypatch.setenv("PUBLIC_APP_URL", NEW)
    monkeypatch.setattr(ProofAssetAgent, "generate_proof", lambda self: {"audit_passed": True, "gates_passed": 6, "gates_total": 6})
    queue = tmp_path / "queue.json"
    run_gtm_pipeline(queue_out_path=queue, sent_log_path=tmp_path / "sent.json")
    text = queue.read_text(encoding="utf-8")
    assert f"free run at {NEW}." in text
    assert "onrender.com" not in text
    assert inspect.signature(run_gtm_pipeline).parameters["dry_run"].default is True


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_the_copied_api_sample_calls_the_site_it_was_copied_from() -> None:
    run = subprocess.run([shutil.which("node"), str(ROOT / "tests" / "js" / "api_sample.mjs")],
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    assert 'BASE_URL = "https://app.example"' in run.stdout
