"""Prices written outside the plan catalogue match what the site charges."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import app
from src.portal.plans import plan_catalog

ROOT = Path(__file__).resolve().parent.parent
SETTINGS = [f"{plan}_{what}" for plan in ("FREE", "TRIAL", "PRO", "BUSINESS", "ENTERPRISE") for what in ("PRICE_PAISE", "MONTHLY_VALUATIONS")]
LISTED = ("free", "pro", "business", "enterprise")


@pytest.fixture
def plans(monkeypatch: pytest.MonkeyPatch) -> dict[str, dict]:
    """The catalogue as it is when no setting overrides it."""
    for name in SETTINGS:
        monkeypatch.delenv(name, raising=False)
    return plan_catalog()


def _read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def test_the_readme_names_each_plan_with_its_price(plans: dict[str, dict]) -> None:
    line = next(line for line in _read("README.md").splitlines() if "**Recurring Billing" in line)
    written = dict(re.findall(r"`(\w+)` \(`\$([\d,]+)", line))
    assert written == {plans[key]["name"]: f"{plans[key]['prices']['USD']:,}" for key in LISTED}


def test_the_launch_guide_lists_the_plans_as_they_are(plans: dict[str, dict]) -> None:
    rows = re.findall(r"^\| (.+?) \| `(\w+)` \| \\\$([\d,]+) \| ₹([\d,]+) \| (\d+) \|$", _read("docs/SAAS_LAUNCH.md"), re.M)
    assert rows == [
        (plans[key]["name"], key, f"{plans[key]['prices']['USD']:,}", f"{plans[key]['prices']['INR']:,}", str(plans[key]["monthly_valuations"]))
        for key in LISTED
    ]


def test_the_launch_guide_gives_the_rupee_prices_to_set_up_in_razorpay(plans: dict[str, dict]) -> None:
    line = next(line for line in _read("docs/SAAS_LAUNCH.md").splitlines() if "create monthly INR plans" in line)
    assert re.findall(r"`₹([\d,]+)` (\w+)", line) == [(f"{plans[key]['prices']['INR']:,}", plans[key]["name"]) for key in LISTED[1:]]


def test_the_sample_settings_do_not_change_a_plan(plans: dict[str, dict], monkeypatch: pytest.MonkeyPatch) -> None:
    sample = dict(re.findall(r"^(\w+)=(\d+)\s*$", _read(".env.example"), re.M))
    given = {name: sample[name] for name in SETTINGS if name in sample}
    assert given
    for name, value in given.items():
        monkeypatch.setenv(name, value)
    assert plan_catalog() == plans


def test_search_engines_are_given_the_real_price_range(plans: dict[str, dict]) -> None:
    page = TestClient(app).get("/app").text
    blocks = [json.loads(block) for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', page, re.S)]
    offers = next(item["offers"] for block in blocks for item in block["@graph"] if "offers" in item)
    prices = [plans[key]["prices"]["USD"] for key in LISTED]
    assert offers["priceCurrency"] == "USD"
    assert (offers["lowPrice"], offers["highPrice"], offers["offerCount"]) == (str(min(prices)), str(max(prices)), len(prices))
