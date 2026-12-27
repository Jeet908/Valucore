"""Every page shares one button style, and public pages carry the small-screen menu."""
import pytest
from fastapi.testclient import TestClient

from app import app

PUBLIC_PAGES = ["/", "/pricing", "/tools/dcf-calculator", "/tools/rule-11ua-calculator", "/terms", "/privacy", "/about", "/contact", "/refunds"]


@pytest.fixture(scope="module")
def client():
    return TestClient(app)


@pytest.mark.parametrize("path", [*PUBLIC_PAGES, "/app"])
def test_every_page_loads_the_shared_buttons(client, path):
    response = client.get(path)
    assert response.status_code == 200
    assert "/static/buttons.css" in response.text


@pytest.mark.parametrize("path", PUBLIC_PAGES)
def test_public_pages_load_the_small_screen_menu(client, path):
    page = client.get(path).text
    assert "/static/site-chrome.css" in page
    assert "/static/site-chrome.js" in page


@pytest.mark.parametrize("asset", ["buttons.css", "site-chrome.css", "site-chrome.js"])
def test_shared_assets_are_served(client, asset):
    assert client.get(f"/static/{asset}").status_code == 200
