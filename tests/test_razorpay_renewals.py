"""A customer who pays in rupees keeps the plan for as long as Razorpay charges them, and no longer."""
from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import app
from src.portal import database
from src.portal.database import Subscription, init_database, utc_now
from src.portal.plans import effective_plan
from tests.test_billing_sso_and_gating import _create_test_user
from tests.test_stripe_renewals import NEW_END, OLD_END, _in_days, _status_and_days_left

SECRET = "placeholder"
TEN_YEARS = 3650  # Razorpay also names the day of the last of the 120 monthly charges


@pytest.fixture
def customer(monkeypatch: pytest.MonkeyPatch) -> tuple[str, str]:
    """A Pro customer whose month ends tomorrow: the user's id and the subscription's number at Razorpay."""
    init_database()
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", SECRET)
    number = f"sub_{uuid.uuid4().hex[:12]}"
    with database.SessionLocal() as db:
        user_id = _create_test_user(db, f"rupees_{uuid.uuid4().hex[:8]}@firm.example", plan_key="pro").id
        subscription = db.get(Subscription, user_id)
        subscription.provider = "razorpay"
        subscription.provider_subscription_id = number
        subscription.current_period_end = utc_now() + timedelta(days=OLD_END)
        db.commit()
    return user_id, number


def _razorpay_says(event: str, number: str, status: str, end: int | None = NEW_END, message_id: str | None = None) -> str:
    """Send a signed message like the samples in Razorpay's documentation; `end` is the days until the charged month ends."""
    about: dict[str, Any] = {
        "id": number, "entity": "subscription", "status": status,
        "current_end": None if end is None else _in_days(end), "end_at": _in_days(TEN_YEARS),
    }
    body = json.dumps({"entity": "event", "event": f"subscription.{event}", "payload": {"subscription": {"entity": about}}})
    answer = TestClient(app).post("/api/v1/billing/webhook", content=body, headers={
        "X-Razorpay-Signature": hmac.new(SECRET.encode(), body.encode(), hashlib.sha256).hexdigest(),
        "X-Razorpay-Event-Id": message_id or uuid.uuid4().hex,
    })
    assert answer.status_code == 200
    return answer.json()["status"]


def _plan(user_id: str) -> str:
    with database.SessionLocal() as db:
        return effective_plan(db, user_id)[0]


def test_a_monthly_charge_extends_the_plan(customer: tuple[str, str]) -> None:
    user_id, number = customer
    _razorpay_says("charged", number, "active")
    assert _status_and_days_left(user_id) == ("active", NEW_END)
    assert _plan(user_id) == "pro"


def test_a_failed_charge_stops_the_plan_until_a_later_one_succeeds(customer: tuple[str, str]) -> None:
    user_id, number = customer
    _razorpay_says("pending", number, "pending")
    assert _status_and_days_left(user_id)[0] == "past_due"
    assert _plan(user_id) == "free"
    _razorpay_says("charged", number, "active")
    assert _status_and_days_left(user_id) == ("active", NEW_END)
    assert _plan(user_id) == "pro"


@pytest.mark.parametrize("event", ["halted", "cancelled", "completed", "paused"])
def test_the_plan_ends_when_razorpay_stops_charging(customer: tuple[str, str], event: str) -> None:
    user_id, number = customer
    _razorpay_says(event, number, event)
    assert _plan(user_id) == "free"


def test_a_card_that_was_only_checked_does_not_give_a_plan(customer: tuple[str, str]) -> None:
    """Before the first charge Razorpay names no month, only the day of the last charge in ten years."""
    user_id, number = customer
    _razorpay_says("authenticated", number, "authenticated", end=None)
    assert _plan(user_id) == "free"


def test_a_repeated_message_counts_once(customer: tuple[str, str]) -> None:
    user_id, number = customer
    message_id = uuid.uuid4().hex
    assert _razorpay_says("charged", number, "active", message_id=message_id) == "accepted"
    assert _razorpay_says("charged", number, "active", end=2 * NEW_END, message_id=message_id) == "already_processed"
    assert _status_and_days_left(user_id) == ("active", NEW_END)


def test_a_charge_for_another_customer_changes_nothing(customer: tuple[str, str]) -> None:
    user_id, _ = customer
    _razorpay_says("charged", "sub_of_someone_else", "active")
    assert _status_and_days_left(user_id) == ("active", OLD_END)
