"""A paying customer keeps the plan for a few days after a failed charge, and is told until when."""
from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import uuid
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi import HTTPException

from src.portal import billing, database
from src.portal.auth import activate_trial
from src.portal.billing import CheckoutRequest, StripeCheckoutRequest, create_checkout, create_stripe_checkout
from src.portal.database import Subscription, User, init_database, utc_now
from src.portal.plans import PAYMENT_GRACE_DAYS, effective_plan
from src.workers import revenue_ops
from tests.test_billing_sso_and_gating import _create_test_user
from tests.test_razorpay_renewals import SECRET, _razorpay_says
from tests.test_stripe_prices import _request
from tests.test_stripe_renewals import NEW_END, _invoice, _status_and_days_left, _stripe_says, _subscription

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Customer:
    user_id: str
    number: str
    provider: str

    def charge_fails(self) -> None:
        """What the provider sends; both already name the end of the month that was not paid for."""
        if self.provider == "razorpay":
            _razorpay_says("pending", self.number, "pending")
            return
        _stripe_says("invoice.payment_failed", _invoice(self.number, "current", NEW_END))
        _stripe_says("customer.subscription.updated", _subscription(self.number, "current", NEW_END) | {"status": "past_due"})

    def charge_succeeds(self) -> None:
        if self.provider == "razorpay":
            _razorpay_says("charged", self.number, "active")
            return
        _stripe_says("invoice.payment_succeeded", _invoice(self.number, "current", NEW_END))

    def days_pass(self, days: int) -> None:
        with database.SessionLocal() as db:
            subscription = db.get(Subscription, self.user_id)
            subscription.current_period_end = subscription.current_period_end - timedelta(days=days)
            db.commit()

    def plan(self) -> str:
        with database.SessionLocal() as db:
            return effective_plan(db, self.user_id)[0]


def _new_customer(monkeypatch: pytest.MonkeyPatch, provider: str, status: str = "active", days_left: int = 0) -> Customer:
    init_database()
    monkeypatch.setattr(billing, "stripe", None)
    monkeypatch.delenv("STRIPE_WEBHOOK_SECRET", raising=False)
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", SECRET)
    number = f"sub_{uuid.uuid4().hex[:12]}"
    with database.SessionLocal() as db:
        user_id = _create_test_user(db, f"grace_{uuid.uuid4().hex[:8]}@firm.example", plan_key="pro").id
        subscription = db.get(Subscription, user_id)
        subscription.provider, subscription.provider_subscription_id, subscription.status = provider, number, status
        subscription.current_period_end = utc_now() + timedelta(days=days_left)
        db.commit()
    return Customer(user_id, number, provider)


@pytest.fixture(params=["stripe", "razorpay"])
def customer(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Customer:
    """A Pro customer whose month has just ended."""
    return _new_customer(monkeypatch, request.param)


def test_the_plan_stays_for_the_grace_days_and_no_longer(customer: Customer) -> None:
    customer.charge_fails()
    assert _status_and_days_left(customer.user_id) == ("past_due", PAYMENT_GRACE_DAYS)
    assert customer.plan() == "pro"
    customer.days_pass(PAYMENT_GRACE_DAYS)
    assert customer.plan() == "free"


def test_a_retry_that_fails_too_adds_no_days(customer: Customer) -> None:
    customer.charge_fails()
    customer.days_pass(2)
    customer.charge_fails()
    assert _status_and_days_left(customer.user_id) == ("past_due", PAYMENT_GRACE_DAYS - 2)


@pytest.mark.parametrize("days", [1, PAYMENT_GRACE_DAYS + 1])
def test_a_later_payment_restores_the_full_month(customer: Customer, days: int) -> None:
    customer.charge_fails()
    customer.days_pass(days)
    customer.charge_succeeds()
    assert _status_and_days_left(customer.user_id) == ("active", NEW_END)
    assert customer.plan() == "pro"


def test_the_order_of_stripes_messages_does_not_matter(monkeypatch: pytest.MonkeyPatch) -> None:
    customer = _new_customer(monkeypatch, "stripe")
    _stripe_says("customer.subscription.updated", _subscription(customer.number, "current", NEW_END))
    _stripe_says("customer.subscription.updated", _subscription(customer.number, "current", NEW_END) | {"status": "past_due"})
    _stripe_says("invoice.payment_failed", _invoice(customer.number, "current", NEW_END))
    assert _status_and_days_left(customer.user_id) == ("past_due", PAYMENT_GRACE_DAYS)


def test_the_days_promised_still_count_when_razorpay_gives_up(monkeypatch: pytest.MonkeyPatch) -> None:
    customer = _new_customer(monkeypatch, "razorpay")
    customer.charge_fails()
    customer.days_pass(PAYMENT_GRACE_DAYS - 1)
    _razorpay_says("halted", customer.number, "halted")
    assert _status_and_days_left(customer.user_id) == ("halted", 1)
    assert customer.plan() == "pro"
    customer.days_pass(1)
    assert customer.plan() == "free"


@pytest.mark.parametrize(("provider", "status"), [("razorpay", "created"), ("razorpay", "authenticated"), ("stripe", "incomplete")])
def test_someone_who_never_paid_gets_no_grace(monkeypatch: pytest.MonkeyPatch, provider: str, status: str) -> None:
    """Before the first charge Razorpay names a day ten years ahead, which must not become the end of a free plan."""
    customer = _new_customer(monkeypatch, provider, status, days_left=3650)
    customer.charge_fails()
    assert customer.plan() == "free"


@pytest.mark.parametrize("checkout", ["stripe", "razorpay"])
def test_a_second_subscription_is_refused_with_the_reason(customer: Customer, checkout: str) -> None:
    customer.charge_fails()
    with database.SessionLocal() as db, pytest.raises(HTTPException) as refused:
        user = db.get(User, customer.user_id)
        if checkout == "stripe":
            asyncio.run(create_stripe_checkout(StripeCheckoutRequest(plan_key="pro"), _request("/"), user=user, db=db))
        else:
            asyncio.run(create_checkout(CheckoutRequest(plan_key="pro"), _request("/"), user=user, db=db))
    assert refused.value.status_code == 409
    assert "last payment failed" in refused.value.detail


def test_starting_a_trial_does_not_replace_the_plan(customer: Customer) -> None:
    customer.charge_fails()
    with database.SessionLocal() as db:
        activate_trial(_request("/"), user=db.get(User, customer.user_id), db=db)
    assert customer.plan() == "pro"
    assert _status_and_days_left(customer.user_id) == ("past_due", PAYMENT_GRACE_DAYS)


@pytest.mark.parametrize(("days", "said"), [(0, "stays active until"), (PAYMENT_GRACE_DAYS + 1, "your plan has stopped")])
def test_the_reminder_says_how_long_the_plan_stays(
    customer: Customer, monkeypatch: pytest.MonkeyPatch, days: int, said: str
) -> None:
    customer.charge_fails()
    customer.days_pass(days)
    sent: dict[str, str] = {}
    monkeypatch.setattr(revenue_ops, "email_delivery_configured", lambda: True)
    monkeypatch.setattr(revenue_ops, "send_email", lambda to, subject, body, **_: sent.update({to: body}))
    with database.SessionLocal() as db:
        revenue_ops.run_trial_expiry_and_dunning_cycle(db)
        user = db.get(User, customer.user_id)
        end = db.get(Subscription, customer.user_id).current_period_end
    assert said in sent[user.email]
    assert (f"{end.day} {end:%B %Y}" in sent[user.email]) is (days == 0)


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_the_account_page_says_how_long_the_plan_stays() -> None:
    run = subprocess.run([shutil.which("node"), str(ROOT / "tests" / "js" / "failed_payment_note.mjs")],
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    notes = json.loads(run.stdout)
    assert f"stays active until {notes['date']}" in notes["stripe"] and "Manage Billing" in notes["stripe"]
    assert f"stays active until {notes['date']}" in notes["razorpay"] and "email from Razorpay" in notes["razorpay"]
    assert "your plan has stopped" in notes["stopped"] and notes["date"] not in notes["stopped"]
