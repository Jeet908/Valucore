"""The About, Contact and Refunds pages, which payment companies ask for before they allow live payments."""
from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from app import app
from src.portal.plans import plan_catalog

NEW_PAGES = {"/about": "About us", "/contact": "Contact us", "/refunds": "Refunds and cancellation"}
ALL_PAGES = ("/", "/app", "/pricing", "/verify", "/tools/rule-11ua-calculator", "/tools/dcf-calculator", "/terms", "/privacy", *NEW_PAGES)
OWNER = {
    "PUBLIC_LEGAL_NAME": "Example Valuation Software",
    "PUBLIC_SUPPORT_EMAIL": "help@example.com",
    "PUBLIC_PHONE": "+91 00000 00000",
    "PUBLIC_ADDRESS": "1 Example Road, Example City 000000",
}


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


@pytest.fixture
def owner(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in OWNER.items():
        monkeypatch.setenv(name, value)


def _main(page: str) -> str:
    return page.split("<main", 1)[1].split("</main>", 1)[0]


@pytest.mark.parametrize("path, title", NEW_PAGES.items())
def test_each_page_is_served_and_listed_for_search_engines(client: TestClient, path: str, title: str) -> None:
    response = client.get(path)
    assert response.status_code == 200
    assert f"<h1>{title}</h1>" in response.text
    assert f"{path}</loc>" in client.get("/sitemap.xml").text


@pytest.mark.parametrize("path", ALL_PAGES)
def test_every_page_links_to_the_company_pages(client: TestClient, path: str) -> None:
    footer = re.search(r'<nav aria-label="Footer">.*?</nav>', client.get(path).text, re.S)
    assert footer
    for target in ("/about", "/contact", "/pricing", "/terms", "/privacy", "/refunds"):
        assert f'href="{target}"' in footer[0]


def test_the_contact_page_shows_the_details_from_the_settings(client: TestClient, owner: None) -> None:
    page = _main(client.get("/contact").text)
    assert "Example Valuation Software" in page
    assert '<a href="mailto:help@example.com">help@example.com</a>' in page
    assert '<a href="tel:+910000000000">+91 00000 00000</a>' in page
    assert "1 Example Road, Example City 000000" in page
    assert "not published yet" not in page


@pytest.mark.parametrize("missing, label", [("PUBLIC_PHONE", "Phone"), ("PUBLIC_ADDRESS", "Address"), ("PUBLIC_SUPPORT_EMAIL", "Email")])
def test_a_detail_that_is_not_set_leaves_no_empty_row(
    client: TestClient, owner: None, monkeypatch: pytest.MonkeyPatch, missing: str, label: str
) -> None:
    assert f"<dt>{label}</dt>" in client.get("/contact").text
    monkeypatch.setenv(missing, " ")
    assert f"<dt>{label}</dt>" not in client.get("/contact").text


def test_without_email_and_phone_the_contact_page_says_so_and_offers_the_form(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in OWNER:
        monkeypatch.delenv(name, raising=False)
    page = _main(client.get("/contact").text)
    assert "not published yet" in page
    assert 'href="/app#quote"' in page


def test_details_are_shown_as_text_and_never_as_page_code(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in OWNER:
        monkeypatch.setenv(name, '"><script>alert(1)</script>@')
    for path in ("/contact", "/about", "/refunds", "/terms"):
        assert "<script>alert(1)" not in client.get(path).text


def test_the_refund_page_and_the_terms_give_the_same_rule(client: TestClient) -> None:
    rule = "non-refundable except where required by applicable consumer law"
    assert rule in client.get("/terms").text
    page = _main(client.get("/refunds").text)
    assert rule in page
    assert "cancel at any time" in page
    assert 'href="/contact"' in page


def test_the_refund_page_names_the_trial_that_is_really_given(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRIAL_MONTHLY_VALUATIONS", "7")
    trial = plan_catalog()["free_trial"]
    assert f"7 valuations over {trial['trial_days']} days" in client.get("/refunds").text


def test_the_privacy_notice_names_the_companies_that_hold_the_data(client: TestClient) -> None:
    page = _main(client.get("/privacy").text)
    assert "cloud hosting (Render)" in page
    assert "account and billing database (Neon)" in page
    assert "Railway" not in page


def test_the_about_page_says_who_runs_the_site(client: TestClient, owner: None) -> None:
    assert "Example Valuation Software" in _main(client.get("/about").text)
