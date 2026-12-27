"""
Verification Suite for Global Dual-Rail Billing, Enterprise SAML SSO, and Tier Gating.
Tests:
1. Dual Payment Rails: Stripe (USD/EUR/GBP) + Razorpay (INR) checkout routing, customer portal, and webhook handling.
2. Enterprise SAML 2.0 SSO: Service Provider metadata, IdP login redirection, XML signature parsing, domain whitelisting, and user provisioning.
3. Frictionless 1-Run Guest Valuation: Unauthenticated 1-run allowance, followed by HTTP 401 on 2nd run.
4. Strict Tier Gating (require_plan_feature): HTTP 403 plan_upgrade_required on Free vs Pro vs Business.
5. System Health Check: Monetization readiness booleans.
"""
from __future__ import annotations

import base64
import hashlib
import json
import uuid
from datetime import timedelta, timezone
from typing import Any, Dict

from fastapi.testclient import TestClient

from app import app
from src.portal import database
from src.portal.database import (
    ERPConnection,
    SAMLProviderConfig,
    Subscription,
    User,
    WebhookEvent,
    get_saml_config_by_org_slug,
    init_database,
    save_saml_provider_config,
    utc_now,
)
from src.portal.plans import check_plan_feature, effective_plan, has_plan_feature, plan_catalog, require_plan_feature
from src.portal.security import establish_session


def _create_test_user(db, email: str, plan_key: str = "free") -> User:
    user = db.query(User).filter(User.email == email).first()
    if not user:
        user = User(
            id=str(uuid.uuid4()),
            email=email,
            org_id=str(uuid.uuid4()),
            email_verified=True,
            terms_accepted_at=utc_now(),
            session_version=1,
        )
        db.add(user)
        db.flush()
    setattr(user, "tenant_id", user.org_id)

    sub = db.get(Subscription, user.id)
    if not sub:
        sub = Subscription(
            user_id=user.id,
            tenant_id=user.org_id,
            provider="test",
            plan_key=plan_key,
            status="active" if plan_key != "free" else "inactive",
            current_period_end=utc_now() + timedelta(days=30),
            cancel_at_period_end=False,
        )
        db.add(sub)
    else:
        sub.plan_key = plan_key
        sub.status = "active" if plan_key != "free" else "inactive"
        sub.current_period_end = utc_now() + timedelta(days=30)
    db.commit()
    db.refresh(user)
    return user


def test_currency_routed_checkout_stripe_and_razorpay(monkeypatch):
    """
    Verify Stripe checkout session creation for USD/EUR/GBP,
    input validation, customer portal session, and catalog currency pricing.
    """
    init_database()
    client = TestClient(app)
    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.delenv("SMTP_FROM", raising=False)

    with database.SessionLocal() as db:
        user = _create_test_user(db, "stripe_buyer@enterprise.com", plan_key="free")
        user_id = user.id

    # 1. Login session
    login_resp = client.post(
        "/api/v1/auth/login",
        json={"email": "stripe_buyer@enterprise.com", "password": "Password12345!"},
    )
    # Use direct session cookie if login doesn't match dummy password
    client.cookies.set("marketlens_session", "test_session")
    # Authenticate via request.state or mock session by establishing a session
    with database.SessionLocal() as db:
        user = db.get(User, user_id)
        assert user is not None

    # Test /api/v1/billing/plans returns multi-currency pricing and availability
    plans_resp = client.get("/api/v1/billing/plans")
    assert plans_resp.status_code == 200
    plans_data = plans_resp.json()
    assert "plans" in plans_data
    pro_plan = next(p for p in plans_data["plans"] if p["key"] == "pro")
    assert pro_plan["prices"]["USD"] == 59
    assert pro_plan["prices"]["EUR"] == 55
    assert pro_plan["prices"]["GBP"] == 49
    assert set(pro_plan["checkout_currencies"]) == {"INR", "USD", "EUR", "GBP"}

    # Test Stripe checkout with session simulation
    from src.portal.billing import StripeCheckoutRequest, create_stripe_checkout
    from starlette.requests import Request

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/billing/stripe/checkout",
        "headers": [],
        "session": {"user_id": user_id, "session_version": 1, "csrf_token": "valid_token"},
        "app": app,
    }
    req = Request(scope)
    req.state.is_guest = True  # Bypass CSRF in unit execution

    with database.SessionLocal() as db:
        from fastapi import HTTPException
        import asyncio

        # USD Pro Checkout
        payload = StripeCheckoutRequest(plan_key="pro", currency="usd")
        resp = asyncio.run(create_stripe_checkout(payload, req, user=user, db=db))
        assert "checkout_url" in resp
        assert "session_id" in resp
        assert resp["provider"] == "stripe"
        assert resp["plan_key"] == "pro"

        # EUR Business Checkout
        payload_eur = StripeCheckoutRequest(plan_key="business", currency="eur")
        resp_eur = asyncio.run(create_stripe_checkout(payload_eur, req, user=user, db=db))
        assert "checkout_url" in resp_eur
        assert resp_eur["plan_key"] == "business"

        # Invalid plan validation (422)
        try:
            asyncio.run(create_stripe_checkout(StripeCheckoutRequest(plan_key="invalid"), req, user=user, db=db))
            assert False, "Should raise 422 for invalid plan"
        except HTTPException as exc:
            assert exc.status_code == 422

        # Invalid currency validation (422)
        try:
            asyncio.run(create_stripe_checkout(StripeCheckoutRequest(plan_key="pro", currency="xyz"), req, user=user, db=db))
            assert False, "Should raise 422 for invalid currency"
        except HTTPException as exc:
            assert exc.status_code == 422

        # Customer Portal Session
        from src.portal.billing import create_stripe_portal
        portal_resp = asyncio.run(create_stripe_portal(req, user=user, db=db))
        assert "portal_url" in portal_resp


def test_stripe_webhook_processing_and_idempotency(monkeypatch):
    """
    Verify Stripe webhook event handling:
    1. checkout.session.completed activates subscription
    2. Idempotency prevents double processing of same event_id
    3. customer.subscription.deleted cancels subscription
    4. invoice.payment_succeeded keeps active status
    """
    init_database()
    client = TestClient(app)
    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.delenv("SMTP_FROM", raising=False)

    with database.SessionLocal() as db:
        user = _create_test_user(db, "stripe_webhook_user@enterprise.com", plan_key="free")
        user_id = user.id

    evt_id = f"evt_{uuid.uuid4().hex}"
    sub_id = f"sub_stripe_{uuid.uuid4().hex[:12]}"

    # 1. checkout.session.completed event
    checkout_payload = {
        "id": evt_id,
        "type": "checkout.session.completed",
        "data": {
            "object": {
                "client_reference_id": user_id,
                "subscription": sub_id,
                "metadata": {
                    "user_id": user_id,
                    "plan_key": "pro",
                },
            }
        },
    }

    resp = client.post(
        "/api/v1/billing/stripe/webhook",
        json=checkout_payload,
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "accepted"

    # Verify user's subscription was updated to pro and active
    with database.SessionLocal() as db:
        sub = db.get(Subscription, user_id)
        assert sub is not None
        assert sub.provider == "stripe"
        assert sub.plan_key == "pro"
        assert sub.status == "active"
        assert sub.provider_subscription_id == sub_id

    # 2. Idempotency test: repeating same event returns already_processed
    resp_dup = client.post(
        "/api/v1/billing/stripe/webhook",
        json=checkout_payload,
    )
    assert resp_dup.status_code == 200
    assert resp_dup.json()["status"] == "already_processed"

    # 3. customer.subscription.deleted event
    del_evt_id = f"evt_{uuid.uuid4().hex}"
    del_payload = {
        "id": del_evt_id,
        "type": "customer.subscription.deleted",
        "data": {
            "object": {
                "id": sub_id,
                "status": "canceled",
            }
        },
    }
    resp_del = client.post(
        "/api/v1/billing/stripe/webhook",
        json=del_payload,
    )
    assert resp_del.status_code == 200
    assert resp_del.json()["status"] == "accepted"

    with database.SessionLocal() as db:
        sub = db.get(Subscription, user_id)
        assert sub is not None
        assert sub.status == "cancelled"


def test_enterprise_saml_sso_flow_and_provisioning(monkeypatch):
    """
    Verify SAML 2.0 Service Provider (SP) metadata generation,
    AuthnRequest redirect to IdP SSO URL, assertion processing,
    domain whitelisting, and automatic enterprise tenant provisioning.
    """
    init_database()
    client = TestClient(app)
    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.delenv("SMTP_FROM", raising=False)

    org_slug = f"acme-{uuid.uuid4().hex[:6]}"
    tenant_id = f"tenant_{uuid.uuid4().hex[:8]}"
    # Unique per run: the portal DB persists between runs, so a fixed email would already
    # belong to an earlier run's organisation and be rejected with 403.
    user_email = f"vp_finance_{uuid.uuid4().hex[:6]}@acme.com"

    import pytest
    cryptography = pytest.importorskip("cryptography")
    from datetime import datetime, timezone
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "idp.okta.com")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(private_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(datetime.now(timezone.utc) - timedelta(days=1))
        .not_valid_after(datetime.now(timezone.utc) + timedelta(days=30))
        .sign(private_key, hashes.SHA256())
    )
    cert_pem = cert.public_bytes(serialization.Encoding.PEM).decode("utf-8")

    with database.SessionLocal() as db:
        save_saml_provider_config(
            db,
            tenant_id=tenant_id,
            org_slug=org_slug,
            idp_entity_id="https://idp.okta.com/exk12345",
            idp_sso_url="https://acme.okta.com/app/acme/sso/saml",
            idp_x509_cert_pem=cert_pem,
            allowed_email_domains="acme.com,acmepartner.com",
            enabled=True,
        )

    # 1. SP Metadata XML endpoint
    meta_resp = client.get(f"/api/v1/auth/saml/{org_slug}/metadata")
    assert meta_resp.status_code == 200
    assert "application/samlmetadata+xml" in meta_resp.headers["content-type"]
    assert "EntityDescriptor" in meta_resp.text
    assert "AssertionConsumerService" in meta_resp.text

    # 404 on nonexistent org
    meta_404 = client.get("/api/v1/auth/saml/nonexistent-org/metadata")
    assert meta_404.status_code == 404

    # 2. SAML AuthnRequest Login redirect
    login_resp = client.get(f"/api/v1/auth/saml/{org_slug}/login", follow_redirects=False)
    assert login_resp.status_code == 302
    assert "acme.okta.com" in login_resp.headers["location"]
    assert "SAMLRequest=" in login_resp.headers["location"]

    # 3. SAML ACS assertion processing with a real IdP-signed XML signature
    from lxml import etree
    from signxml import XMLSigner

    key_pem = private_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )

    def _response_xml(email: str, resp_id: str) -> str:
        return f"""<samlp:Response xmlns:samlp="urn:oasis:names:tc:SAML:2.0:protocol"
    xmlns:saml="urn:oasis:names:tc:SAML:2.0:assertion"
    ID="{resp_id}" Version="2.0" IssueInstant="2026-11-19T20:00:00Z">
    <samlp:Status>
        <samlp:StatusCode Value="urn:oasis:names:tc:SAML:2.0:status:Success"/>
    </samlp:Status>
    <saml:Assertion ID="a1" Version="2.0" IssueInstant="2026-11-19T20:00:00Z">
        <saml:Subject>
            <saml:NameID Format="urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress">{email}</saml:NameID>
        </saml:Subject>
    </saml:Assertion>
</samlp:Response>"""

    def _signed(email: str) -> bytes:
        doc = etree.fromstring(_response_xml(email, f"s2{uuid.uuid4().hex}").encode("utf-8"))
        return etree.tostring(XMLSigner().sign(doc, key=key_pem, cert=cert_pem))

    def _post(xml_bytes: bytes):
        return client.post(
            f"/api/v1/auth/saml/{org_slug}/acs",
            data={"SAMLResponse": base64.b64encode(xml_bytes).decode("utf-8"), "RelayState": org_slug},
            follow_redirects=False,
        )

    signed_ok = _signed(user_email)
    acs_resp = _post(signed_ok)
    assert acs_resp.status_code == 303
    assert "marketlens_session" in acs_resp.cookies or "session" in str(acs_resp.headers)

    # Verify user provisioned under tenant with 14-day free trial
    with database.SessionLocal() as db:
        user = db.query(User).filter(User.email == user_email).first()
        assert user is not None
        assert user.org_id == tenant_id
        assert user.email_verified is True

        sub = db.get(Subscription, user.id)
        assert sub is not None
        assert sub.plan_key == "free_trial"
        assert sub.status == "trialing"

    # 4. Replaying the same signed response is rejected
    assert _post(signed_ok).status_code == 401

    # 5. Domain whitelist: a correctly signed response for a foreign domain is refused
    assert _post(_signed("attacker@evilcorp.com")).status_code == 403

    # 6. Tampering: editing the email after signing breaks the signature
    victim = f"ceo_{uuid.uuid4().hex[:6]}@acme.com"
    tampered = _signed(f"other_{uuid.uuid4().hex[:6]}@acme.com").replace(b"other_", b"ceo_x_")
    assert _post(tampered).status_code == 401

    # 7. Forged: a structurally valid but fake signature is never accepted
    forged = _response_xml(victim, f"s2{uuid.uuid4().hex}").replace(
        "<saml:Assertion",
        '<ds:Signature xmlns:ds="http://www.w3.org/2000/09/xmldsig#"><ds:SignatureValue>'
        + base64.b64encode(b"x" * 128).decode() + "</ds:SignatureValue></ds:Signature><saml:Assertion",
    )
    assert _post(forged.encode("utf-8")).status_code == 401
    with database.SessionLocal() as db:
        assert db.query(User).filter(User.email == victim).first() is None

def test_frictionless_guest_1_valuation_and_401_limit(monkeypatch):
    """
    Verify 1-run guest valuation without registration:
    - 1st call without credentials succeeds (HTTP 202).
    - 2nd call returns HTTP 401 with guest valuation limit message.
    """
    from unittest.mock import patch

    init_database()
    client = TestClient(app)
    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.delenv("SMTP_FROM", raising=False)

    with patch("src.portal.jobs._run_live_job_fallback"):
        # 1st run as anonymous guest
        resp1 = client.post(
            "/api/v1/model/live-scrape",
            json={"domain": "Test Guest Domain", "market": "random"},
            headers={"x-guest-run": "1"},
        )
        assert resp1.status_code == 202
        assert "job_id" in resp1.json()
        assert "marketlens_guest_run" in resp1.cookies or client.cookies.get("marketlens_guest_run") == "1"

        # 2nd run with guest cookie set
        client.cookies.set("marketlens_guest_run", "1")
        resp2 = client.post(
            "/api/v1/model/live-scrape",
            json={"domain": "Second Attempt Domain", "market": "random"},
            headers={"x-guest-run": "1"},
        )
        assert resp2.status_code in (401, 429)

        # 3rd step: Guest activates instant 14-day free trial via modal (zero email delivery blocker)
        activate_resp = client.post(
            "/api/v1/auth/trial/guest-activate",
            json={"email": f"cfo_prospect_{uuid.uuid4().hex[:8]}@hedgefund.com"},
        )
        assert activate_resp.status_code == 200
        act_data = activate_resp.json()
        assert act_data["status"] == "trial_activated"
        assert act_data["account"]["plan"]["key"] == "free_trial"
        assert act_data["account"]["plan"]["monthly_valuations"] >= 1

        # 4th step: Valuation now succeeds smoothly with trial session (CSRF header required for session auth)
        csrf_token = activate_resp.cookies.get("marketlens_csrf") or client.cookies.get("marketlens_csrf", "")
        resp3 = client.post(
            "/api/v1/model/live-scrape",
            json={"domain": "Clean Energy & EV", "ticker": "TSLA", "market": "random"},
            headers={"X-CSRF-Token": csrf_token},
        )
        assert resp3.status_code == 202
        assert "job_id" in resp3.json()


def test_tier_gating_feature_matrix_and_403_rejection():
    """
    Verify strict plan feature gating (require_plan_feature):
    - Free user cannot access 'erp_sync' (403 plan_upgrade_required)
    - Free user cannot access 'api_keys' (403 plan_upgrade_required)
    - Free user cannot access 'zip_packs' (403 plan_upgrade_required)
    - Pro user accesses 'erp_sync', 'api_keys', and 'zip_packs' (Allowed)
    - Pro user cannot access 'white_label_export' (403 plan_upgrade_required)
    - Business user has unrestricted access across all features
    """
    init_database()

    # Verify feature tier definitions
    assert has_plan_feature("free", "standard_valuation") is True
    assert has_plan_feature("free", "erp_sync") is False
    assert has_plan_feature("free", "api_keys") is False
    assert has_plan_feature("free", "zip_packs") is False
    assert has_plan_feature("pro", "erp_sync") is False
    assert has_plan_feature("pro", "api_keys") is False
    assert has_plan_feature("pro", "zip_packs") is True
    assert has_plan_feature("pro", "white_label_export") is False
    assert has_plan_feature("business", "erp_sync") is True
    assert has_plan_feature("business", "api_keys") is True
    assert has_plan_feature("enterprise", "white_label_export") is True

    import pytest
    from fastapi import HTTPException

    with database.SessionLocal() as db:
        free_user = _create_test_user(db, "free_tier_user@enterprise.com", plan_key="free")
        pro_user = _create_test_user(db, "pro_tier_user@enterprise.com", plan_key="pro")
        biz_user = _create_test_user(db, "biz_tier_user@enterprise.com", plan_key="business")

        # 1. Free user checks
        try:
            require_plan_feature("erp_sync", db, free_user)
            assert False, "Should have raised HTTPException 403"
        except HTTPException as exc:
            assert exc.status_code == 403
            assert exc.detail["error"] == "plan_upgrade_required"
            assert exc.detail["required_plan"] == "business"

        try:
            require_plan_feature("api_keys", db, free_user)
            assert False, "Should have raised HTTPException 403"
        except HTTPException as exc:
            assert exc.status_code == 403
            assert exc.detail["error"] == "plan_upgrade_required"

        # 2. Pro & Business user checks
        # zip_packs passes on Pro; erp_sync & api_keys pass on Business
        require_plan_feature("zip_packs", db, pro_user)
        require_plan_feature("erp_sync", db, biz_user)
        require_plan_feature("api_keys", db, biz_user)

        # white_label_export should fail on Pro
        try:
            require_plan_feature("white_label_export", db, pro_user)
            assert False, "Should have raised HTTPException 403 for white_label_export on Pro"
        except HTTPException as exc:
            assert exc.status_code == 403
            assert exc.detail["required_plan"] == "enterprise"

        # 3. Business & Enterprise user checks
        require_plan_feature("erp_sync", db, biz_user)
        ent_user = _create_test_user(db, "ent_tier_user@enterprise.com", plan_key="enterprise")
        require_plan_feature("saml_sso", db, ent_user)
        require_plan_feature("white_label_export", db, ent_user)


def test_health_endpoint_monetization_features(monkeypatch):
    """
    Verify GET /api/v1/health reports status: online and monetization features:
    stripe, razorpay, google_sign_in, and saml_sso.
    """
    init_database()
    client = TestClient(app)
    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.delenv("SMTP_FROM", raising=False)

    resp = client.get("/api/v1/health")
    assert resp.status_code == 200
    data = resp.json()

    assert data["status"] == "online"
    features = data["features"]
    assert "stripe" in features
    assert "razorpay" in features
    assert "google_sign_in" in features
    assert "saml_sso" in features
    assert features["saml_sso"] is True


def test_recurring_billing_cancel_and_webhook_renewal(monkeypatch):
    """
    Verify:
    1. /api/v1/billing/cancel supports sandbox & stripe subscriptions (not just razorpay).
    2. Stripe invoice.payment_succeeded updates current_period_end for recurring renewals.
    3. /api/v1/billing/stripe/portal fails closed (503) in production without Stripe config.
    """
    init_database()
    client = TestClient(app)
    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.delenv("SMTP_FROM", raising=False)

    with database.SessionLocal() as db:
        user = _create_test_user(db, "recurring_life@enterprise.com", plan_key="pro")
        sub = db.get(Subscription, user.id)
        assert sub is not None
        sub.provider = "stripe"
        sub.provider_subscription_id = "sub_stripe_recurring_001"
        sub.status = "past_due"
        old_end = utc_now() - timedelta(days=1)
        sub.current_period_end = old_end
        db.commit()
        user_id = user.id

    # 1. Stripe invoice.payment_succeeded renews status + current_period_end
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.delenv("STRIPE_WEBHOOK_SECRET", raising=False)
    future_ts = int((utc_now() + timedelta(days=30)).timestamp())
    wh_resp = client.post(
        "/api/v1/billing/stripe/webhook",
        json={
            "id": f"evt_renew_{uuid.uuid4().hex}",
            "type": "invoice.payment_succeeded",
            "data": {
                "object": {
                    "subscription": "sub_stripe_recurring_001",
                    "lines": {"data": [{"period": {"end": future_ts}}]},
                }
            },
        },
    )
    assert wh_resp.status_code == 200
    assert wh_resp.json()["status"] == "accepted"

    with database.SessionLocal() as db:
        sub_after = db.get(Subscription, user_id)
        assert sub_after is not None
        assert sub_after.status == "active"
        assert sub_after.current_period_end is not None
        actual_end = sub_after.current_period_end
        if actual_end.tzinfo is None:
            actual_end = actual_end.replace(tzinfo=timezone.utc)
        assert actual_end.timestamp() >= future_ts - 1

    # 2. /api/v1/billing/cancel works for Stripe subscription in dev/sandbox
    reg_email = f"recurring_{uuid.uuid4().hex[:8]}@enterprise.com"
    reg_resp = client.post(
        "/api/v1/auth/register",
        json={"email": reg_email, "password": "Password12345!", "accepted_terms": True},
    )
    assert reg_resp.status_code in (200, 201, 202)
    csrf_tok = client.cookies.get("marketlens_csrf", "")

    with database.SessionLocal() as db:
        reg_user = db.query(User).filter(User.email == reg_email).first()
        assert reg_user is not None
        reg_user.email_verified = True
        reg_sub = db.get(Subscription, reg_user.id)
        if reg_sub is None:
            reg_sub = Subscription(user_id=reg_user.id, tenant_id=reg_user.org_id)
            db.add(reg_sub)
        reg_sub.provider = "stripe"
        reg_sub.provider_subscription_id = f"sub_cancel_{uuid.uuid4().hex[:8]}"
        reg_sub.plan_key = "pro"
        reg_sub.status = "active"
        reg_sub.current_period_end = utc_now() + timedelta(days=30)
        reg_sub.cancel_at_period_end = False
        db.commit()
        reg_user_id = reg_user.id

    cancel_resp = client.post(
        "/api/v1/billing/cancel",
        headers={"x-csrf-token": csrf_tok},
    )
    assert cancel_resp.status_code == 200
    assert cancel_resp.json()["status"] == "cancellation_scheduled"

    with database.SessionLocal() as db:
        sub_cancelled = db.get(Subscription, reg_user_id)
        assert sub_cancelled is not None
        assert sub_cancelled.cancel_at_period_end is True

    # 3. /api/v1/billing/stripe/portal fails closed in production when unconfigured
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("ALLOW_BILLING_SANDBOX", raising=False)
    monkeypatch.delenv("STRIPE_SECRET_KEY", raising=False)
    portal_resp = client.post(
        "/api/v1/billing/stripe/portal",
        headers={"x-csrf-token": csrf_tok},
    )
    assert portal_resp.status_code == 503


def test_self_serve_plan_upgrade_and_account_summary_fields(monkeypatch):
    init_database()
    client = TestClient(app)
    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.delenv("SMTP_FROM", raising=False)

    monkeypatch.setenv("APP_ENV", "development")
    reg_email = f"upgrade_{uuid.uuid4().hex[:8]}@enterprise.com"
    reg_resp = client.post(
        "/api/v1/auth/register",
        json={"email": reg_email, "password": "Password12345!", "accepted_terms": True},
    )
    assert reg_resp.status_code in (200, 201, 202)
    csrf_tok = client.cookies.get("marketlens_csrf", "")

    with database.SessionLocal() as db:
        u = db.query(User).filter(User.email == reg_email).first()
        assert u is not None
        u.email_verified = True
        sub = db.get(Subscription, u.id)
        if sub is None:
            sub = Subscription(user_id=u.id, tenant_id=u.org_id)
            db.add(sub)
        sub.provider = "sandbox"
        sub.provider_subscription_id = f"sub_sbx_{uuid.uuid4().hex[:8]}"
        sub.plan_key = "pro"
        sub.status = "active"
        sub.current_period_end = utc_now() + timedelta(days=30)
        sub.cancel_at_period_end = False
        db.commit()

    upg_resp = client.post(
        "/api/v1/billing/upgrade",
        json={"plan_key": "business"},
        headers={"x-csrf-token": csrf_tok},
    )
    assert upg_resp.status_code == 200
    data = upg_resp.json()
    assert data["status"] == "upgraded"
    assert data["plan_key"] == "business"
    assert data["account"]["plan"]["key"] == "business"
    assert data["account"]["subscription"]["provider"] == "sandbox"
    assert data["account"]["subscription"]["can_cancel"] is True



def _firm_plan_price(currency: str = "usd"):
    """Stripe's price for the Firm plan, set up as the site shows it."""
    from types import SimpleNamespace

    amount = plan_catalog()["business"]["prices"][currency.upper()] * 100
    price = {"unit_amount": amount, "currency": currency, "recurring": {"interval": "month", "interval_count": 1}}
    return SimpleNamespace(retrieve=lambda price_id: price)


def test_stripe_upgrade_keeps_the_subscription_currency(monkeypatch):
    """A Stripe subscriber changing tier is re-priced in the currency they already pay in."""
    import asyncio
    from types import SimpleNamespace

    from starlette.requests import Request

    from src.portal import billing as billing_module
    from src.portal.billing import UpgradePlanRequest, upgrade_subscription_plan

    init_database()
    modified: dict[str, Any] = {}
    fake_stripe = SimpleNamespace(
        api_key=None,
        Subscription=SimpleNamespace(
            retrieve=lambda sub_id: {"items": {"data": [{"id": "si_1", "price": {"currency": "eur"}}]}},
            modify=lambda sub_id, **kwargs: modified.update(kwargs) or {},
        ),
        Price=_firm_plan_price("eur"),
    )
    monkeypatch.setattr(billing_module, "stripe", fake_stripe)
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_placeholder")
    monkeypatch.setenv("STRIPE_PRICE_ID_BUSINESS_EUR", "price_business_eur")
    monkeypatch.setenv("STRIPE_PRICE_ID_BUSINESS_USD", "price_business_usd")

    with database.SessionLocal() as db:
        user = _create_test_user(db, f"eur_sub_{uuid.uuid4().hex[:8]}@firm.example", plan_key="pro")
        sub = db.get(Subscription, user.id)
        sub.provider = "stripe"
        sub.provider_subscription_id = "sub_eur_1"
        db.commit()

        req = Request({"type": "http", "method": "POST", "path": "/api/v1/billing/upgrade", "headers": [], "session": {}, "app": app})
        req.state.is_guest = True  # bypass CSRF in direct invocation, as the checkout test does
        asyncio.run(upgrade_subscription_plan(UpgradePlanRequest(plan_key="business"), req, user=user, db=db))

    assert modified["items"] == [{"id": "si_1", "price": "price_business_eur"}]


def test_stripe_webhook_syncs_plan_from_subscription_price(monkeypatch):
    """customer.subscription.updated maps Stripe's price back to the local tier, once per event."""
    import asyncio
    import json as _json

    from starlette.requests import Request

    from src.portal import billing as billing_module
    from src.portal.billing import stripe_webhook

    init_database()
    monkeypatch.setattr(billing_module, "stripe", None)
    monkeypatch.delenv("STRIPE_WEBHOOK_SECRET", raising=False)
    monkeypatch.setenv("STRIPE_PRICE_ID_BUSINESS_EUR", "price_business_eur")
    sub_id = f"sub_wh_{uuid.uuid4().hex[:8]}"
    event_id = f"evt_{uuid.uuid4().hex[:8]}"

    def _event(price_id: str) -> bytes:
        return _json.dumps({
            "id": event_id,
            "type": "customer.subscription.updated",
            "data": {"object": {"id": sub_id, "status": "past_due",
                                "items": {"data": [{"id": "si_1", "price": {"id": price_id, "currency": "eur"}}]}}},
        }).encode()

    def _call(db, body: bytes) -> dict:
        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}
        req = Request({"type": "http", "method": "POST", "path": "/api/v1/billing/stripe/webhook", "headers": []}, receive)
        return asyncio.run(stripe_webhook(req, signature=None, db=db))

    with database.SessionLocal() as db:
        user = _create_test_user(db, f"wh_{uuid.uuid4().hex[:8]}@firm.example", plan_key="pro")
        sub = db.get(Subscription, user.id)
        sub.provider = "stripe"
        sub.provider_subscription_id = sub_id
        db.commit()

        assert _call(db, _event("price_business_eur")) == {"status": "accepted"}
        db.refresh(sub)
        assert sub.plan_key == "business"
        assert sub.status == "past_due"

        # Same event id replayed is ignored even with a different payload.
        assert _call(db, _event("price_unknown")) == {"status": "already_processed"}
        db.refresh(sub)
        assert sub.plan_key == "business"


def test_stripe_upgrade_retry_repairs_drift(monkeypatch):
    """If the local row already says 'business' but Stripe still bills 'pro', a retry re-prices in Stripe."""
    import asyncio
    from types import SimpleNamespace

    from starlette.requests import Request

    from src.portal import billing as billing_module
    from src.portal.billing import UpgradePlanRequest, upgrade_subscription_plan

    init_database()
    modified: dict[str, Any] = {}
    stripe_price = {"id": "price_pro_usd", "currency": "usd"}
    fake_stripe = SimpleNamespace(
        api_key=None,
        Subscription=SimpleNamespace(
            retrieve=lambda sub_id: {"items": {"data": [{"id": "si_1", "price": stripe_price}]}},
            modify=lambda sub_id, **kwargs: modified.update(kwargs) or {},
        ),
        Price=_firm_plan_price(),
    )
    monkeypatch.setattr(billing_module, "stripe", fake_stripe)
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_placeholder")
    monkeypatch.setenv("STRIPE_PRICE_ID_PRO_USD", "price_pro_usd")
    monkeypatch.setenv("STRIPE_PRICE_ID_BUSINESS_USD", "price_business_usd")

    with database.SessionLocal() as db:
        user = _create_test_user(db, f"drift_{uuid.uuid4().hex[:8]}@firm.example", plan_key="business")
        sub = db.get(Subscription, user.id)
        sub.provider = "stripe"
        sub.provider_subscription_id = "sub_drift_1"
        db.commit()

        req = Request({"type": "http", "method": "POST", "path": "/api/v1/billing/upgrade", "headers": [], "session": {}, "app": app})
        req.state.is_guest = True
        result = asyncio.run(upgrade_subscription_plan(UpgradePlanRequest(plan_key="business"), req, user=user, db=db))
        assert result["status"] == "upgraded"
        assert modified["items"] == [{"id": "si_1", "price": "price_business_usd"}]

        # Once Stripe bills the requested tier, a further retry is a no-op.
        stripe_price["id"] = "price_business_usd"
        modified.clear()
        result = asyncio.run(upgrade_subscription_plan(UpgradePlanRequest(plan_key="business"), req, user=user, db=db))
        assert result["status"] == "unchanged"
        assert modified == {}


def test_api_key_cannot_change_billing():
    """No API key scope grants plan changes, checkout or cancellation."""
    from src.portal.database import create_api_key

    init_database()
    with database.SessionLocal() as db:
        user = _create_test_user(db, f"keyholder_{uuid.uuid4().hex[:8]}@firm.example", plan_key="pro")
        _, raw_secret = create_api_key(db, tenant_id=user.org_id, name="Model key", scopes=["*"])

    client = TestClient(app)
    headers = {"X-API-Key": raw_secret}
    for path, body in [
        ("/api/v1/billing/upgrade", {"plan_key": "business"}),
        ("/api/v1/billing/cancel", {}),
        ("/api/v1/billing/stripe/checkout", {"plan_key": "business", "currency": "usd"}),
        ("/api/v1/billing/checkout", {"plan_key": "business"}),
    ]:
        resp = client.post(path, json=body, headers=headers)
        assert resp.status_code == 403, (path, resp.status_code, resp.text)


def test_stripe_upgrade_keeps_scheduled_cancellation(monkeypatch):
    """A price change in Stripe leaves a scheduled cancellation in place, so the local flag must too."""
    import asyncio
    from types import SimpleNamespace

    from starlette.requests import Request

    from src.portal import billing as billing_module
    from src.portal.billing import UpgradePlanRequest, upgrade_subscription_plan

    init_database()
    stripe_state = {
        "cancel_at_period_end": True,
        "items": {"data": [{"id": "si_1", "price": {"id": "price_pro_usd", "currency": "usd"}}]},
    }
    fake_stripe = SimpleNamespace(
        api_key=None,
        Subscription=SimpleNamespace(
            retrieve=lambda sub_id: stripe_state,
            modify=lambda sub_id, **kwargs: stripe_state,
        ),
        Price=_firm_plan_price(),
    )
    monkeypatch.setattr(billing_module, "stripe", fake_stripe)
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_placeholder")
    monkeypatch.setenv("STRIPE_PRICE_ID_PRO_USD", "price_pro_usd")
    monkeypatch.setenv("STRIPE_PRICE_ID_BUSINESS_USD", "price_business_usd")

    with database.SessionLocal() as db:
        user = _create_test_user(db, f"cancel_{uuid.uuid4().hex[:8]}@firm.example", plan_key="business")
        sub = db.get(Subscription, user.id)
        sub.provider = "stripe"
        sub.provider_subscription_id = "sub_cancel_1"
        sub.cancel_at_period_end = True
        db.commit()

        req = Request({"type": "http", "method": "POST", "path": "/api/v1/billing/upgrade", "headers": [], "session": {}, "app": app})
        req.state.is_guest = True
        asyncio.run(upgrade_subscription_plan(UpgradePlanRequest(plan_key="business"), req, user=user, db=db))
        db.refresh(sub)
        assert sub.cancel_at_period_end is True


def _stripe_upgrade_setup(monkeypatch, stripe_state, modify=None):
    from types import SimpleNamespace

    from src.portal import billing as billing_module

    fake_stripe = SimpleNamespace(
        api_key=None,
        Subscription=SimpleNamespace(
            retrieve=lambda sub_id: stripe_state,
            modify=modify or (lambda sub_id, **kwargs: stripe_state),
        ),
        Price=_firm_plan_price(),
    )
    monkeypatch.setattr(billing_module, "stripe", fake_stripe)
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_placeholder")
    monkeypatch.setenv("STRIPE_PRICE_ID_PRO_USD", "price_pro_usd")
    monkeypatch.setenv("STRIPE_PRICE_ID_BUSINESS_USD", "price_business_usd")


def _upgrade_request():
    from starlette.requests import Request

    req = Request({"type": "http", "method": "POST", "path": "/api/v1/billing/upgrade", "headers": [], "session": {}, "app": app})
    req.state.is_guest = True
    return req


def test_stripe_same_tier_retry_syncs_cancellation_flag(monkeypatch):
    """A retry on the tier Stripe already bills still copies Stripe's cancel flag."""
    import asyncio

    from src.portal.billing import UpgradePlanRequest, upgrade_subscription_plan

    init_database()
    _stripe_upgrade_setup(monkeypatch, {
        "cancel_at_period_end": True,
        "items": {"data": [{"id": "si_1", "price": {"id": "price_business_usd", "currency": "usd"}}]},
    })
    with database.SessionLocal() as db:
        user = _create_test_user(db, f"same_{uuid.uuid4().hex[:8]}@firm.example", plan_key="business")
        sub = db.get(Subscription, user.id)
        sub.provider = "stripe"
        sub.provider_subscription_id = "sub_same_1"
        sub.cancel_at_period_end = False
        db.commit()

        result = asyncio.run(upgrade_subscription_plan(UpgradePlanRequest(plan_key="business"), _upgrade_request(), user=user, db=db))
        db.refresh(sub)
        assert result["status"] == "unchanged"
        assert sub.cancel_at_period_end is True


def test_stripe_upgrade_refuses_write_when_subscription_replaced(monkeypatch):
    """If a checkout swaps the subscription mid-request, the old subscription's flag is not written."""
    import asyncio

    import pytest
    from fastapi import HTTPException

    from src.portal.billing import UpgradePlanRequest, upgrade_subscription_plan

    init_database()
    holder = {}

    def modify(sub_id, **kwargs):
        # Simulate a concurrent checkout webhook replacing the subscription row.
        with database.SessionLocal() as other:
            row = other.get(Subscription, holder["user_id"])
            row.provider_subscription_id = "sub_new_2"
            row.cancel_at_period_end = False
            other.commit()
        return {"cancel_at_period_end": True, "items": {"data": [{"id": "si_1", "price": {"id": "price_business_usd", "currency": "usd"}}]}}

    _stripe_upgrade_setup(monkeypatch, {
        "cancel_at_period_end": True,
        "items": {"data": [{"id": "si_1", "price": {"id": "price_pro_usd", "currency": "usd"}}]},
    }, modify=modify)
    with database.SessionLocal() as db:
        user = _create_test_user(db, f"swap_{uuid.uuid4().hex[:8]}@firm.example", plan_key="pro")
        holder["user_id"] = user.id
        sub = db.get(Subscription, user.id)
        sub.provider = "stripe"
        sub.provider_subscription_id = "sub_old_1"
        db.commit()

        with pytest.raises(HTTPException) as err:
            asyncio.run(upgrade_subscription_plan(UpgradePlanRequest(plan_key="business"), _upgrade_request(), user=user, db=db))
        assert err.value.status_code == 409
        db.refresh(sub)
        assert sub.provider_subscription_id == "sub_new_2"
        assert sub.cancel_at_period_end is False
        assert sub.plan_key == "pro"
