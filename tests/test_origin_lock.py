"""The origin lock: with ORIGIN_AUTH_SECRET set, only requests that came through Cloudflare reach the app."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app import app, origin_lock_allows

SECRET = "test-origin-secret-value"


def test_lock_is_off_without_a_secret():
    assert origin_lock_allows("/pricing", None, "")


def test_lock_requires_the_exact_secret():
    assert origin_lock_allows("/pricing", SECRET, SECRET)
    assert not origin_lock_allows("/pricing", None, SECRET)
    assert not origin_lock_allows("/pricing", SECRET + "x", SECRET)


def test_health_check_is_exempt():
    assert origin_lock_allows("/api/v1/health", None, SECRET)


def test_direct_requests_are_refused_when_locked(monkeypatch):
    monkeypatch.setenv("ORIGIN_AUTH_SECRET", SECRET)
    client = TestClient(app)
    assert client.get("/pricing").status_code == 404
    assert client.get("/pricing", headers={"cf-connecting-ip": "1.2.3.4"}).status_code == 404
    assert client.get("/pricing", headers={"x-origin-auth": SECRET}).status_code == 200
    assert client.get("/api/v1/health").status_code in (200, 503)


def test_unlocked_app_serves_as_before(monkeypatch):
    monkeypatch.delenv("ORIGIN_AUTH_SECRET", raising=False)
    assert TestClient(app).get("/pricing").status_code == 200
