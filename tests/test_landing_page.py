"""The public landing page at / and the product at /app."""
from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app import app

client = TestClient(app)
LANDING = Path("src/portal/landing.html")


def test_landing_served_at_root_with_cta_to_app():
    response = client.get("/")
    assert response.status_code == 200
    assert "Valuation reports in" in response.text
    assert 'href="/app"' in response.text
    assert "/static/landing.js" in response.text


def test_portal_served_at_app():
    response = client.get("/app")
    assert response.status_code == 200
    assert "/api/v1/model/generate-pack" in response.text


def test_legacy_email_links_forward_to_app():
    response = client.get("/?verify_email=abc123", follow_redirects=False)
    assert response.status_code == 307
    assert response.headers["location"] == "/app?verify_email=abc123"


def test_landing_assets_are_served():
    for asset in ("/static/landing.css", "/static/landing.js"):
        assert client.get(asset).status_code == 200


def test_landing_has_no_inline_scripts_or_handlers():
    html = LANDING.read_text(encoding="utf-8")
    assert "<script>" not in html
    assert "onclick=" not in html.lower()


def test_landing_makes_no_unverifiable_claims():
    html = LANDING.read_text(encoding="utf-8").lower()
    for phrase in ("testimonial", "trusted by", "customers worldwide", "fortune 500 clients"):
        assert phrase not in html


def test_pricing_page_holds_plans_and_questions():
    response = client.get("/pricing")
    assert response.status_code == 200
    assert "₹4,999" in response.text
    assert "Fair questions." in response.text
    assert 'href="/pricing"' in client.get("/").text


def test_pricing_page_listed_in_sitemap():
    assert "/pricing</loc>" in client.get("/sitemap.xml").text
