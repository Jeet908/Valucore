"""
Tests for Autonomous Ops:
  1. Rate-limited SecurityAndDebugWatchdog webhook alerting
  2. Idempotent Trial-Expiry & Past-Due Dunning RevenueOps cycle
"""
from __future__ import annotations

import json
import uuid
from datetime import timedelta

from src.observability.security_watchdog import SecurityAndDebugWatchdog
from src.portal import database
from src.portal.database import Subscription, User, init_database, utc_now
from src.workers.revenue_ops import run_trial_expiry_and_dunning_cycle


def test_watchdog_webhook_alerting_and_cooldown(monkeypatch):
    wd = SecurityAndDebugWatchdog(alert_cooldown_seconds=3600)
    monkeypatch.setenv("SECURITY_ALERT_WEBHOOK_URL", "https://hooks.example.test/alerts")

    sent_payloads = []

    class _FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def _fake_urlopen(req, timeout=5.0):
        sent_payloads.append(json.loads(req.data.decode("utf-8")))
        return _FakeResp()

    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen)

    first = wd.notify_if_needed(
        alert_key="posture:critical",
        title="Critical Drift",
        detail="ALLOW_BILLING_SANDBOX enabled",
        severity="CRITICAL",
    )
    second = wd.notify_if_needed(
        alert_key="posture:critical",
        title="Critical Drift",
        detail="ALLOW_BILLING_SANDBOX enabled",
        severity="CRITICAL",
    )
    assert first is True
    assert second is False  # Suppressed by 1h rate-limit cooldown
    assert len(sent_payloads) == 1
    assert sent_payloads[0]["severity"] == "CRITICAL"


def test_revenue_ops_trial_expiry_and_dunning_idempotent(monkeypatch):
    init_database()
    now = utc_now()

    trial_email = f"trial_{uuid.uuid4().hex[:8]}@example.com"
    past_due_email = f"pastdue_{uuid.uuid4().hex[:8]}@example.com"

    with database.SessionLocal() as db:
        u1 = User(id=str(uuid.uuid4()), email=trial_email, email_verified=True, google_subject=trial_email)
        u2 = User(id=str(uuid.uuid4()), email=past_due_email, email_verified=True)
        db.add_all([u1, u2])
        db.flush()

        db.add(
            Subscription(
                user_id=u1.id,
                tenant_id=u1.id,
                provider="trial",
                plan_key="pro",
                status="active",
                current_period_end=now + timedelta(days=2),
            )
        )
        db.add(
            Subscription(
                user_id=u2.id,
                tenant_id=u2.id,
                provider="stripe",
                plan_key="business",
                status="past_due",
                current_period_end=now - timedelta(days=1),
            )
        )
        db.commit()

        sent = []
        monkeypatch.setattr("src.workers.revenue_ops.email_delivery_configured", lambda: True)
        monkeypatch.setattr("src.workers.revenue_ops.send_email", lambda to, subj, body, **_: sent.append((to, subj)))

        res1 = run_trial_expiry_and_dunning_cycle(db, now=now)
        assert res1["trial_reminders_sent"] >= 1
        assert res1["dunning_reminders_sent"] >= 1
        sent_emails = {to for to, _ in sent}
        assert trial_email in sent_emails
        assert past_due_email in sent_emails

        # Second run on same day must be idempotent (no duplicate emails)
        sent_before = len(sent)
        res2 = run_trial_expiry_and_dunning_cycle(db, now=now)
        assert res2["trial_reminders_sent"] == 0
        assert res2["dunning_reminders_sent"] == 0
        assert res2["skipped_already_notified"] >= 2
        assert len(sent) == sent_before
