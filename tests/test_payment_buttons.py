"""A plan's payment button is on only when the payment service behind it is set up."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import app
from src.portal import billing

ROOT = Path(__file__).resolve().parents[1]
PORTAL = ROOT / "src" / "portal"
RAZORPAY = ("RAZORPAY_KEY_ID", "RAZORPAY_KEY_SECRET", "RAZORPAY_WEBHOOK_SECRET", "RAZORPAY_PLAN_ID_PRO")
STRIPE = ("STRIPE_SECRET_KEY", "STRIPE_WEBHOOK_SECRET", "STRIPE_PRICE_ID_PRO_USD")
CLOSED = "Online payment is not open yet."
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")


@pytest.fixture
def live_site(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    """The site as customers see it, with no payment service set up."""
    monkeypatch.setattr(billing, "is_production", lambda: True)
    monkeypatch.delenv("ALLOW_BILLING_SANDBOX", raising=False)
    for plan in ("PRO", "BUSINESS", "ENTERPRISE"):
        monkeypatch.delenv(f"RAZORPAY_PLAN_ID_{plan}", raising=False)
        for ending in ("", "_USD", "_EUR", "_GBP"):
            monkeypatch.delenv(f"STRIPE_PRICE_ID_{plan}{ending}", raising=False)
    for name in RAZORPAY + STRIPE:
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def _payable() -> dict[str, list[str]]:
    plans = TestClient(app).get("/api/v1/billing/plans").json()["plans"]
    return {plan["key"]: plan["checkout_currencies"] for plan in plans}


def _set(site: pytest.MonkeyPatch, names: tuple[str, ...], *, but: str = "") -> None:
    for name in names:
        if name != but:
            site.setenv(name, "placeholder")


def test_nothing_can_be_paid_before_a_payment_service_is_set_up(live_site: pytest.MonkeyPatch) -> None:
    assert _payable() == {"pro": [], "business": [], "enterprise": []}


def test_razorpay_opens_rupees_for_the_plans_it_has(live_site: pytest.MonkeyPatch) -> None:
    _set(live_site, RAZORPAY)
    assert _payable() == {"pro": ["INR"], "business": [], "enterprise": []}


def test_stripe_opens_the_currencies_it_has_a_price_for(live_site: pytest.MonkeyPatch) -> None:
    _set(live_site, (*STRIPE, "STRIPE_PRICE_ID_PRO_GBP"))
    assert _payable() == {"pro": ["USD", "GBP"], "business": [], "enterprise": []}


@pytest.mark.parametrize(("service", "missing"), [(names, name) for names in (RAZORPAY, STRIPE) for name in names])
def test_a_half_finished_setup_opens_nothing(live_site: pytest.MonkeyPatch, service: tuple[str, ...], missing: str) -> None:
    """That includes the webhook secret: without it a customer could pay and the site would not hear of it."""
    _set(live_site, service, but=missing)
    assert _payable()["pro"] == []


def test_a_copy_for_trying_things_out_offers_every_currency(live_site: pytest.MonkeyPatch) -> None:
    live_site.setattr(billing, "is_production", lambda: False)
    assert all(set(currencies) == {"INR", "USD", "EUR", "GBP"} for currencies in _payable().values())


@pytest.fixture(scope="module")
def pages() -> dict:
    """What the plan cards and the pricing page show, with payment open and closed."""
    run = subprocess.run([shutil.which("node"), str(ROOT / "tests" / "js" / "plan_buttons.mjs")],
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


@needs_node
@pytest.mark.parametrize("payment", ["closed", "onlyDollars", "unknown"])
def test_plans_that_cannot_be_paid_say_so_instead_of_failing(pages: dict, payment: str) -> None:
    cards = pages["app"][payment]["cards"]
    assert cards["pro"] == {"button": "Choose Pro", "on": False, "cardLink": False, "note": CLOSED}
    assert pages["app"][payment]["saysHowToPay"] is False


@needs_node
def test_requests_by_email_stay_open_without_a_payment_service(pages: dict) -> None:
    cards = pages["app"]["closed"]["cards"]
    assert cards["business"] == {"button": "Choose Firm", "on": True, "cardLink": False, "note": CLOSED}
    assert cards["enterprise"] == {"button": "Talk to us", "on": True, "cardLink": False, "note": ""}


@needs_node
def test_every_plan_can_be_chosen_once_payment_is_open(pages: dict) -> None:
    shown = pages["app"]["open"]
    assert shown["cards"] == {
        "pro": {"button": "Choose Pro", "on": True, "cardLink": False, "note": ""},
        "business": {"button": "Choose Firm", "on": True, "cardLink": True, "note": ""},
        "enterprise": {"button": "Talk to us", "on": True, "cardLink": False, "note": ""},
    }
    assert shown["saysHowToPay"] is True


@needs_node
def test_a_customer_sees_no_payment_note_on_the_plan_they_have(pages: dict) -> None:
    assert pages["app"]["ownPlan"]["cards"]["pro"] == {"button": "Current Active Tier", "on": False, "cardLink": False, "note": ""}


@needs_node
def test_visitors_are_not_told_about_the_sites_settings(pages: dict) -> None:
    assert pages["noteFromSettings"] == ""


@needs_node
def test_the_pricing_page_turns_its_pro_button_off_too(pages: dict) -> None:
    assert pages["pricing"]["closed"] == {"note": True, "removed": ["href"], "set": {"role": "link", "aria-disabled": "true"}}
    for payment in ("open", "offline"):
        assert pages["pricing"][payment] == {"note": False, "removed": [], "set": {}}


def test_the_pages_have_the_parts_the_scripts_look_for() -> None:
    pricing, portal = ((PORTAL / name).read_text(encoding="utf-8") for name in ("pricing.html", "index.html"))
    assert re.search(r'<a [^>]*id="choose-pro"[^>]*href="/app#pricing"', pricing)
    assert re.search(rf'<p [^>]*id="payment-closed" hidden>{re.escape(CLOSED)}</p>', pricing)
    assert "/static/pricing.js" in pricing
    assert re.search(r'<span id="payment-methods" hidden>Pay by card or UPI\.</span>', portal)
