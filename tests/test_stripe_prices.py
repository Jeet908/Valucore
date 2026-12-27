"""A plan is only sold through Stripe at the price the site shows, whichever version of Stripe's library is installed."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import time
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from starlette.requests import Request

from app import app
from src.portal import billing, database
from src.portal.billing import StripeCheckoutRequest, UpgradePlanRequest, create_stripe_checkout, upgrade_subscription_plan
from src.portal.database import Subscription, init_database
from src.portal.plans import plan_catalog
from src.portal.stripe_answers import charges_the_shown_price
from tests.test_billing_sso_and_gating import _create_test_user

WEBHOOK_SECRET = "whsec_placeholder"
CASES = [(plan, currency) for plan in ("pro", "business", "enterprise") for currency in ("usd", "eur", "gbp", "inr")]


class StripeAnswer:
    """Like the objects of Stripe's library since version 15: fields are attributes, and it is not a dictionary."""

    def __init__(self, fields: dict[str, Any]) -> None:
        self._fields = fields

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_") or name not in self._fields:
            raise AttributeError(name)
        value = self._fields[name]
        return StripeAnswer(value) if isinstance(value, dict) else value

    def to_dict(self) -> dict[str, Any]:
        return json.loads(json.dumps(self._fields))


def _price(plan: str, currency: str, /, **changes: Any) -> dict[str, Any]:
    amount = plan_catalog()[plan]["prices"][currency.upper()] * 100
    return {"id": f"price_{plan}", "currency": currency, "unit_amount": amount, "recurring": {"interval": "month", "interval_count": 1}} | changes


def _request(path: str) -> Request:
    request = Request({"type": "http", "method": "POST", "path": path, "headers": [(b"host", b"testserver")], "scheme": "http",
                       "server": ("testserver", 80), "query_string": b"", "session": {}, "app": app})
    request.state.is_guest = True  # no browser, so no CSRF token
    return request


@pytest.fixture
def stripe_account(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """A Stripe account that sells Pro and Firm in dollars; `price` is what it answers for either."""
    init_database()
    account = SimpleNamespace(price=_price("pro", "usd"), sold=[], changed=[], subscription={
        "id": "sub_1", "cancel_at_period_end": False, "items": {"data": [{"id": "si_1", "price": {"id": "price_pro", "currency": "usd"}}]}})

    def sell(**order: Any) -> StripeAnswer:
        account.sold.append(order)
        return StripeAnswer({"id": "cs_1", "url": "https://checkout.stripe.example/cs_1"})

    def change(sub_id: str, **order: Any) -> StripeAnswer:
        account.changed.append(order)
        return StripeAnswer(account.subscription)

    def look_up(price_id: str) -> StripeAnswer:
        if account.price is None:
            raise ConnectionError("Stripe does not answer")
        return StripeAnswer(account.price)

    monkeypatch.setattr(billing, "stripe", SimpleNamespace(
        api_key=None,
        Price=SimpleNamespace(retrieve=look_up),
        checkout=SimpleNamespace(Session=SimpleNamespace(create=sell)),
        Subscription=SimpleNamespace(retrieve=lambda sub_id: StripeAnswer(account.subscription), modify=change),
        Webhook=SimpleNamespace(construct_event=lambda body, signature, secret: StripeAnswer(json.loads(body))),
    ))
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_placeholder")
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", WEBHOOK_SECRET)
    monkeypatch.setenv("STRIPE_PRICE_ID_PRO_USD", "price_pro")
    monkeypatch.setenv("STRIPE_PRICE_ID_BUSINESS_USD", "price_business")
    return account


def _check_out(plan: str = "pro") -> dict[str, Any]:
    with database.SessionLocal() as db:
        user = _create_test_user(db, f"card_{uuid.uuid4().hex[:8]}@firm.example")
        db.commit()
        return asyncio.run(create_stripe_checkout(StripeCheckoutRequest(plan_key=plan), _request("/api/v1/billing/stripe/checkout"), user=user, db=db))


def _change_plan(plan: str = "business") -> tuple[str, dict[str, Any] | HTTPException]:
    """The plan the customer has afterwards, and what the site answered."""
    with database.SessionLocal() as db:
        user = _create_test_user(db, f"change_{uuid.uuid4().hex[:8]}@firm.example", plan_key="pro")
        subscription = db.get(Subscription, user.id)
        subscription.provider = "stripe"
        subscription.provider_subscription_id = f"sub_{uuid.uuid4().hex[:8]}"
        db.commit()
        try:
            answer = asyncio.run(upgrade_subscription_plan(UpgradePlanRequest(plan_key=plan), _request("/api/v1/billing/upgrade"), user=user, db=db))
        except HTTPException as refused:
            answer = refused
        db.refresh(subscription)
        return subscription.plan_key, answer


@pytest.mark.parametrize(("plan", "currency"), CASES)
def test_the_price_shown_for_every_plan_and_currency_is_accepted(plan: str, currency: str) -> None:
    assert charges_the_shown_price(_price(plan, currency), plan_catalog()[plan], currency)


@pytest.mark.parametrize("wrong", [
    {"unit_amount": 49900}, {"unit_amount": 59}, {"unit_amount": None}, {"currency": "eur"},
    {"recurring": {"interval": "year", "interval_count": 1}}, {"recurring": {"interval": "month", "interval_count": 3}}, {"recurring": None},
])
def test_any_other_price_is_not(wrong: dict[str, Any]) -> None:
    assert not charges_the_shown_price(_price("pro", "usd", **wrong), plan_catalog()["pro"], "usd")


def test_a_currency_the_site_shows_no_price_in_is_not_accepted() -> None:
    assert not charges_the_shown_price(_price("pro", "usd", currency="aud"), plan_catalog()["pro"], "aud")


def test_checkout_opens_when_the_price_matches(stripe_account: SimpleNamespace) -> None:
    assert _check_out()["checkout_url"] == "https://checkout.stripe.example/cs_1"
    assert stripe_account.sold[0]["line_items"] == [{"price": "price_pro", "quantity": 1}]


@pytest.mark.parametrize("production", [True, False])
def test_checkout_is_refused_when_stripe_would_charge_something_else(
    stripe_account: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, production: bool
) -> None:
    monkeypatch.setattr(billing, "is_production", lambda: production)
    stripe_account.price = _price("pro", "usd", unit_amount=49900)
    with pytest.raises(HTTPException) as refused:
        _check_out()
    assert refused.value.status_code == 503
    assert "Pro" in refused.value.detail and "not been charged" in refused.value.detail
    assert stripe_account.sold == []
    assert "price_pro" in caplog.text and "49900 usd" in caplog.text


def test_checkout_is_not_opened_when_the_price_cannot_be_looked_up(stripe_account: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(billing, "is_production", lambda: True)
    monkeypatch.delenv("ALLOW_BILLING_SANDBOX", raising=False)
    stripe_account.price = None
    with pytest.raises(HTTPException) as refused:
        _check_out()
    assert refused.value.status_code == 502
    assert stripe_account.sold == []


def test_a_plan_change_goes_through_when_the_price_matches(stripe_account: SimpleNamespace) -> None:
    stripe_account.price = _price("business", "usd")
    plan, answer = _change_plan()
    assert (plan, answer["status"]) == ("business", "upgraded")
    assert stripe_account.changed[0]["items"] == [{"id": "si_1", "price": "price_business"}]


def test_a_plan_change_is_refused_when_stripe_would_charge_something_else(stripe_account: SimpleNamespace) -> None:
    stripe_account.price = _price("business", "usd", unit_amount=149900)
    plan, answer = _change_plan()
    assert isinstance(answer, HTTPException) and answer.status_code == 503
    assert plan == "pro"
    assert stripe_account.changed == []


def _notify_of_payment() -> tuple[int, str]:
    """Send a signed payment notification for a new customer: the answer's code and the plan the customer has afterwards."""
    with database.SessionLocal() as db:
        user_id = _create_test_user(db, f"paid_{uuid.uuid4().hex[:8]}@firm.example").id
        db.commit()
    body = json.dumps({"id": f"evt_{uuid.uuid4().hex}", "object": "event", "type": "checkout.session.completed", "data": {"object": {
        "id": "cs_1", "object": "checkout.session", "payment_status": "paid", "client_reference_id": user_id,
        "subscription": f"sub_{uuid.uuid4().hex[:8]}", "metadata": {"plan_key": "business"}}}})
    sent = int(time.time())
    signature = hmac.new(WEBHOOK_SECRET.encode(), f"{sent}.{body}".encode(), hashlib.sha256).hexdigest()
    answer = TestClient(app, raise_server_exceptions=False).post(
        "/api/v1/billing/stripe/webhook", content=body, headers={"Stripe-Signature": f"t={sent},v1={signature}"})
    with database.SessionLocal() as db:
        return answer.status_code, db.get(Subscription, user_id).plan_key


def test_a_customer_who_paid_gets_the_plan(stripe_account: SimpleNamespace) -> None:
    assert _notify_of_payment() == (200, "business")


def test_a_customer_who_paid_gets_the_plan_with_the_real_library(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(billing, "stripe", pytest.importorskip("stripe"))
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", WEBHOOK_SECRET)
    init_database()
    assert _notify_of_payment() == (200, "business")
