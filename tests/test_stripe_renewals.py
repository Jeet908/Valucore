"""A customer whose card is charged for another month keeps the plan, in Stripe's current messages and in the older ones."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import app
from src.portal import billing, database
from src.portal.database import Subscription, init_database, utc_now
from src.portal.plans import PAYMENT_GRACE_DAYS
from tests.test_billing_sso_and_gating import _create_test_user

SHAPES = ["current", "before 2025"]
OLD_END = 1  # days until the period paid for so far ends
NEW_END = 31


@pytest.fixture
def customer(monkeypatch: pytest.MonkeyPatch) -> tuple[str, str]:
    """A Pro customer whose month ends tomorrow: the user's id and the subscription's number at Stripe."""
    init_database()
    monkeypatch.setattr(billing, "stripe", None)
    monkeypatch.delenv("STRIPE_WEBHOOK_SECRET", raising=False)
    number = f"sub_{uuid.uuid4().hex[:12]}"
    with database.SessionLocal() as db:
        user_id = _create_test_user(db, f"renews_{uuid.uuid4().hex[:8]}@firm.example", plan_key="pro").id
        subscription = db.get(Subscription, user_id)
        subscription.provider = "stripe"
        subscription.provider_subscription_id = number
        subscription.current_period_end = utc_now() + timedelta(days=OLD_END)
        db.commit()
    return user_id, number


def _in_days(days: int) -> int:
    return int((utc_now() + timedelta(days=days)).timestamp())


def _invoice(number: str, shape: str, *ends: int) -> dict[str, Any]:
    """An invoice with a line for each period, given as the days until it ends."""
    invoice = {"id": "in_1", "period_end": _in_days(0), "lines": {"data": [{"period": {"end": _in_days(end)}} for end in ends]}}
    if shape == "current":
        return invoice | {"parent": {"type": "subscription_details", "subscription_details": {"subscription": number}}}
    return invoice | {"subscription": number}


def _subscription(number: str, shape: str, end: int) -> dict[str, Any]:
    item = {"id": "si_1", "price": {"id": "price_unknown"}}
    if shape == "current":
        return {"id": number, "status": "active", "items": {"data": [item | {"current_period_end": _in_days(end)}]}}
    return {"id": number, "status": "active", "current_period_end": _in_days(end), "items": {"data": [item]}}


def _stripe_says(kind: str, about: dict[str, Any]) -> None:
    message = {"id": f"evt_{uuid.uuid4().hex}", "type": kind, "data": {"object": about}}
    assert TestClient(app).post("/api/v1/billing/stripe/webhook", json=message).status_code == 200


def _status_and_days_left(user_id: str) -> tuple[str, int]:
    with database.SessionLocal() as db:
        subscription = db.get(Subscription, user_id)
        end = subscription.current_period_end
        end = end if end.tzinfo else end.replace(tzinfo=timezone.utc)
        return subscription.status, round((end - datetime.now(timezone.utc)) / timedelta(days=1))


@pytest.mark.parametrize("shape", SHAPES)
def test_a_paid_renewal_extends_the_plan(customer: tuple[str, str], shape: str) -> None:
    user_id, number = customer
    _stripe_says("invoice.payment_succeeded", _invoice(number, shape, NEW_END))
    assert _status_and_days_left(user_id) == ("active", NEW_END)


@pytest.mark.parametrize("shape", SHAPES)
def test_a_new_period_extends_the_plan(customer: tuple[str, str], shape: str) -> None:
    user_id, number = customer
    _stripe_says("customer.subscription.updated", _subscription(number, shape, NEW_END))
    assert _status_and_days_left(user_id) == ("active", NEW_END)


@pytest.mark.parametrize("shape", SHAPES)
def test_the_renewal_after_a_plan_change_extends_the_plan(customer: tuple[str, str], shape: str) -> None:
    """Stripe lists what the change cost in the old period first, and the new period after it."""
    user_id, number = customer
    _stripe_says("invoice.payment_succeeded", _invoice(number, shape, 0, 0, NEW_END))
    assert _status_and_days_left(user_id) == ("active", NEW_END)


@pytest.mark.parametrize("shape", SHAPES)
def test_a_failed_payment_is_noticed_and_a_later_one_restores_the_plan(customer: tuple[str, str], shape: str) -> None:
    user_id, number = customer
    _stripe_says("invoice.payment_failed", _invoice(number, shape, NEW_END))
    assert _status_and_days_left(user_id) == ("past_due", PAYMENT_GRACE_DAYS)
    _stripe_says("invoice.payment_succeeded", _invoice(number, shape, NEW_END))
    assert _status_and_days_left(user_id) == ("active", NEW_END)


@pytest.mark.parametrize("parent", [None, {"type": "quote_details", "subscription_details": None}])
def test_an_invoice_without_a_subscription_changes_nothing(customer: tuple[str, str], parent: dict[str, Any] | None) -> None:
    user_id, number = customer
    _stripe_says("invoice.payment_succeeded", _invoice(number, "current", NEW_END) | {"parent": parent})
    assert _status_and_days_left(user_id) == ("active", OLD_END)


def test_a_message_without_a_date_leaves_the_date_alone(customer: tuple[str, str]) -> None:
    user_id, number = customer
    _stripe_says("customer.subscription.updated", {"id": number, "status": "active"})
    assert _status_and_days_left(user_id) == ("active", OLD_END)
