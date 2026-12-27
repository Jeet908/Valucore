"""
revenue_ops.py — Reminder emails about failed payments and ending trials.

The site's hourly work (`app.py`) sends them, and so does the daily Celery Beat task where one runs.
A customer gets each reminder once:
  1. when a payment failed, saying until which day the plan stays;
  2. when that day has passed and the plan has stopped;
  3. up to three days before a free trial ends.
`WebhookEvent` keeps which ones went out (`dunning:<user_id>:<last day>:<kind>`).
"""
from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import exists, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from src.portal import database
from src.portal.database import EmailToken, FirmMember, Subscription, User, WebhookEvent, utc_now
from src.portal.mailer import email_delivery_configured, owner_address, send_email
from src.portal.payment_setup import checkout_currencies
from src.portal.plans import plan_catalog
from src.runtime_config import public_app_url

logger = logging.getLogger(__name__)

TRIAL_NOTICE = timedelta(days=3)
# How long after a plan stopped its email may still go out, for instance once email works again.
STOPPED_NOTICE = timedelta(days=3)


@dataclass(frozen=True)
class Reminder:
    key: str
    recipient: str
    subject: str
    body: str
    about_trial: bool = False


def _as_utc(moment: datetime) -> datetime:
    return moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment


def _written(day: datetime) -> str:
    return f"{day.day} {day:%B %Y}"


def _key(user: User, end: datetime, kind: str) -> str:
    return f"dunning:{user.id}:{end:%Y-%m-%d}:{kind}"


def _letter(text: str) -> str:
    return f"Hello,\n\n{text}\n\nRegards,\nParvouch"


def _payment_reminder(sub: Subscription, user: User, now: datetime) -> Reminder:
    end = _as_utc(sub.current_period_end)
    plan = plan_catalog().get(sub.plan_key, {}).get("name", sub.plan_key.title())
    fix = (
        "use the link in the email from Razorpay."
        if sub.provider == "razorpay"
        else f"choose Manage Billing on your account page: {public_app_url()}/app"
    )
    failed = f"Your last payment for Parvouch ({plan} plan) failed"
    if now < end:
        text = f"{failed}. Your plan stays active until {_written(end)}.\n\nTo keep it, {fix}"
        return Reminder(_key(user, end, "payment_failed"), user.email, "Your Parvouch payment failed", _letter(text))
    text = f"{failed}, so your plan has stopped.\n\nTo restart it, {fix}"
    return Reminder(_key(user, end, "plan_stopped"), user.email, "Your Parvouch plan has stopped", _letter(text))


def _trial_reminder(sub: Subscription, user: User) -> Reminder:
    end = _as_utc(sub.current_period_end)
    monthly = plan_catalog()["free"]["monthly_valuations"]
    # The site's pages sell in rupees. While that is closed, a plan can only be arranged by writing to the owner.
    keep_pro = (
        f"To keep everything in Pro, choose a plan: {public_app_url()}/pricing"
        if "INR" in checkout_currencies("pro")
        else "Online payment is not open yet. If you want to keep everything in Pro, reply to this email and we will write back."
    )
    text = (
        f"Your free trial of Parvouch ends on {_written(end)}. You will not be charged.\n\n"
        f"Your account then moves to the Free plan, with {monthly} valuation{'' if monthly == 1 else 's'} a month. "
        f"{keep_pro}"
    )
    subject = f"Your Parvouch trial ends on {_written(end)}"
    return Reminder(_key(user, end, "trial_ending"), user.email, subject, _letter(text), about_trial=True)


def _failed_payments(db: Session, now: datetime) -> Sequence[Any]:
    """Customers whose payment failed, from the first failure until shortly after the plan stopped."""
    return db.execute(
        select(Subscription, User)
        .join(User, Subscription.user_id == User.id)
        .where(Subscription.status.in_(("past_due", "halted")), Subscription.current_period_end > now - STOPPED_NOTICE)
    ).all()


def _ending_trials(db: Session, now: datetime) -> Sequence[Any]:
    """Trials about to end, of people who confirmed their address and are not covered by a firm's plan.

    The quick trial takes any address and marks it as verified, so that mark alone does not show whose it is.
    """
    confirmed = or_(
        User.google_subject.is_not(None),
        Subscription.provider == "saml_sso",
        exists().where(EmailToken.user_id == User.id, EmailToken.used_at.is_not(None)),
    )
    return db.execute(
        select(Subscription, User)
        .join(User, Subscription.user_id == User.id)
        .where(
            Subscription.status.in_(("active", "trialing")),
            Subscription.provider.in_(("trial", "saml_sso")),
            Subscription.current_period_end > now,
            Subscription.current_period_end <= now + TRIAL_NOTICE,
            confirmed,
            ~exists().where(FirmMember.user_id == User.id),
        )
    ).all()


def _due_reminders(db: Session, now: datetime) -> list[Reminder]:
    payments = [_payment_reminder(sub, user, now) for sub, user in _failed_payments(db, now)]
    trials = [_trial_reminder(sub, user) for sub, user in _ending_trials(db, now)]
    return [reminder for reminder in payments + trials if not reminder.recipient.endswith(".local")]


def _send_once(db: Session, reminder: Reminder) -> bool:
    """Send a reminder unless another copy of the site has taken it. One that cannot be sent waits for the next hour."""
    taken = WebhookEvent(event_id=reminder.key)
    db.add(taken)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return False
    try:
        # Brevo may send from an address of its own, so a reply needs to be told where to go.
        send_email(reminder.recipient, reminder.subject, reminder.body, reply_to=owner_address())
    except (OSError, RuntimeError) as exc:
        logger.warning("Reminder %s could not be sent and will be tried again: %s", reminder.key, exc)
        db.delete(taken)
        db.commit()
        return False
    return True


def run_trial_expiry_and_dunning_cycle(db: Session, *, now: datetime | None = None, dry_run: bool = False) -> dict[str, Any]:
    """Send every reminder that is due and has not gone out yet."""
    ref_now = _as_utc(now) if now else utc_now()
    smtp_ready = email_delivery_configured()
    due = _due_reminders(db, ref_now)
    waiting = [reminder for reminder in due if db.get(WebhookEvent, reminder.key) is None]
    may_send = smtp_ready and not dry_run
    sent = [reminder for reminder in waiting if _send_once(db, reminder)] if may_send else []
    return {
        "as_of": ref_now.isoformat(),
        "smtp_configured": smtp_ready,
        "dry_run": dry_run,
        "trial_reminders_sent": sum(reminder.about_trial for reminder in sent),
        "dunning_reminders_sent": sum(not reminder.about_trial for reminder in sent),
        "dry_run_queued": 0 if may_send else len(waiting),
        "skipped_already_notified": len(due) - len(waiting),
    }


def send_due_reminders() -> dict[str, Any]:
    with database.SessionLocal() as db:
        return run_trial_expiry_and_dunning_cycle(db)
