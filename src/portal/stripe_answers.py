"""Reading what Stripe answers. In 2025 Stripe moved some fields; which place it uses depends on the account's version."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from typing import Any

SMALLEST_UNITS = 100  # Stripe counts in cents, pence and paise


def as_dict(answer: Any) -> dict[str, Any]:
    """What Stripe answered, as a dictionary. Its library returned dictionaries itself until version 15."""
    return answer if isinstance(answer, dict) else answer.to_dict()


def charges_the_shown_price(price: Mapping[str, Any], plan: Mapping[str, Any], currency: str) -> bool:
    """Whether a price set up in Stripe charges what the site shows for the plan: the amount, the currency, every month."""
    shown = plan["prices"].get(currency.upper())
    period = price.get("recurring") or {}
    return (
        shown is not None
        and price.get("unit_amount") == shown * SMALLEST_UNITS
        and price.get("currency") == currency.lower()
        and period.get("interval") == "month"
        and period.get("interval_count") == 1
    )


def _latest(times: Iterable[int | None]) -> datetime | None:
    known = [int(time) for time in times if time]
    return datetime.fromtimestamp(max(known), tz=timezone.utc) if known else None


def _listed(answer: Mapping[str, Any], name: str) -> list[dict[str, Any]]:
    return (answer.get(name) or {}).get("data") or []


def subscription_period_end(subscription: Mapping[str, Any]) -> datetime | None:
    """When the current period of a subscription ends. The date is on its items; it used to be on the subscription."""
    items = _listed(subscription, "items")
    return _latest([subscription.get("current_period_end"), *(item.get("current_period_end") for item in items)])


def invoice_subscription(invoice: Mapping[str, Any]) -> str | None:
    """The number of the subscription an invoice is for. It is under `parent`; it used to be on the invoice."""
    details = (invoice.get("parent") or {}).get("subscription_details") or {}
    return details.get("subscription") or invoice.get("subscription")


def invoice_period_end(invoice: Mapping[str, Any]) -> datetime | None:
    """When the period an invoice pays for ends. After a plan change its first lines are about the period before."""
    return _latest((line.get("period") or {}).get("end") for line in _listed(invoice, "lines"))
