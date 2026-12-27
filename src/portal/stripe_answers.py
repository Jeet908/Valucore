"""Reading what Stripe answers."""
from __future__ import annotations

from collections.abc import Mapping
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
