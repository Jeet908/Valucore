"""
revenue_ops.py — Autonomous Trial-Expiry & Past-Due Dunning Agent.

Runs daily via Celery Beat (`daily_dunning_and_trial_check_task`) to:
  1. Remind trial users whose period expires within 3 days.
  2. Notify `past_due` subscribers to update payment details.
Uses `WebhookEvent` with daily idempotency keys (`dunning:<user_id>:<date>:<kind>`)
so restarts or retries never double-notify a user.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.portal.database import Subscription, User, WebhookEvent, utc_now
from src.portal.mailer import email_delivery_configured, send_email
from src.runtime_config import public_app_url

logger = logging.getLogger(__name__)


def _normalize_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def run_trial_expiry_and_dunning_cycle(
    db: Session,
    *,
    now: Optional[datetime] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """
    Scan active trials expiring within 3 days and past-due subscriptions,
    dispatching at most one reminder per user per day.
    """
    ref_now = _normalize_utc(now) or utc_now()
    date_key = ref_now.strftime("%Y-%m-%d")
    trial_cutoff = ref_now + timedelta(days=3)
    app_url = public_app_url()
    smtp_ready = email_delivery_configured()

    rows = db.execute(select(Subscription, User).join(User, Subscription.user_id == User.id)).all()

    trial_reminders = 0
    dunning_reminders = 0
    skipped_already_notified = 0
    dry_run_count = 0

    for sub, user in rows:
        if not user.email or user.email.endswith(".local"):
            continue

        notice_kind: Optional[str] = None
        subject = ""
        body = ""

        period_end = _normalize_utc(sub.current_period_end)
        if sub.status == "past_due":
            notice_kind = "past_due"
            subject = "Action required: Update payment method for Parvouch"
            in_grace = period_end is not None and ref_now < period_end
            outcome = (
                f"failed. Your plan stays active until {period_end.strftime('%Y-%m-%d')}.\n"
                f"Please update your billing details at {app_url} before then to keep it."
                if in_grace
                else f"failed, so your plan has stopped.\n"
                f"Please update your billing details at {app_url} to restart it."
            )
            body = (
                f"Hello,\n\n"
                f"Your last payment for Parvouch ({sub.plan_key.title()}) {outcome}\n\n"
                f"Regards,\nParvouch Billing"
            )
        elif (
            sub.status in ("active", "trialing")
            and sub.provider in ("trial", "saml_sso")
            and period_end is not None
            and ref_now < period_end <= trial_cutoff
        ):
            days_left = max(1, int((period_end - ref_now).total_seconds() // 86400) + 1)
            notice_kind = "trial_expiring"
            subject = f"Your Parvouch trial ends in {days_left} day(s)"
            body = (
                f"Hello,\n\n"
                f"Your Parvouch trial ({sub.plan_key.title()}) expires in {days_left} day(s) "
                f"on {period_end.strftime('%Y-%m-%d')}.\n"
                f"Upgrade at {app_url} to retain 8-tab Excel, Vector PDF, PPTX board packs, and API access.\n\n"
                f"Regards,\nParvouch Team"
            )

        if not notice_kind:
            continue

        event_id = f"dunning:{user.id}:{date_key}:{notice_kind}"
        if db.get(WebhookEvent, event_id) is not None:
            skipped_already_notified += 1
            continue

        if dry_run or not smtp_ready:
            dry_run_count += 1
            continue

        try:
            send_email(user.email, subject, body)
            db.add(WebhookEvent(event_id=event_id))
            db.commit()
            if notice_kind == "past_due":
                dunning_reminders += 1
            else:
                trial_reminders += 1
        except Exception as exc:
            logger.warning("RevenueOps email failed for user %s (%s): %s", user.id, notice_kind, exc)
            db.rollback()

    return {
        "as_of": ref_now.isoformat(),
        "smtp_configured": smtp_ready,
        "dry_run": dry_run,
        "trial_reminders_sent": trial_reminders,
        "dunning_reminders_sent": dunning_reminders,
        "dry_run_queued": dry_run_count,
        "skipped_already_notified": skipped_already_notified,
    }
