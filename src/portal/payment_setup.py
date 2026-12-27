"""Which currencies a paid plan can be bought in, judged by the payment settings that are in place."""
from __future__ import annotations

import os

from .plans import plan_catalog

# The webhook secrets count too: without them a customer could pay and the site would not hear of it.
_RAZORPAY_SETTINGS = ("RAZORPAY_KEY_ID", "RAZORPAY_KEY_SECRET", "RAZORPAY_WEBHOOK_SECRET")
_STRIPE_SETTINGS = ("STRIPE_SECRET_KEY", "STRIPE_WEBHOOK_SECRET")
_STRIPE_CURRENCIES = ("USD", "EUR", "GBP")


def stripe_price_setting(plan_key: str, currency: str) -> str | None:
    """The id of the Stripe price for a plan, or None if there is none for this currency."""
    name = f"STRIPE_PRICE_ID_{plan_key.upper()}"
    return os.environ.get(f"{name}_{currency.upper()}") or os.environ.get(name) or None


def _all_set(names: tuple[str, ...]) -> bool:
    return all(os.environ.get(name) for name in names)


def checkout_currencies(plan_key: str) -> list[str]:
    """Rupees are paid through Razorpay, the other currencies through Stripe."""
    razorpay_plan = str(plan_catalog()[plan_key]["razorpay_plan_env"])
    rupees = ["INR"] if _all_set((*_RAZORPAY_SETTINGS, razorpay_plan)) else []
    if not _all_set(_STRIPE_SETTINGS):
        return rupees
    return rupees + [currency for currency in _STRIPE_CURRENCIES if stripe_price_setting(plan_key, currency)]
