"""Production must refuse placeholder or malformed secrets; development keeps working."""
from __future__ import annotations

import pytest
from cryptography.fernet import Fernet

from src.runtime_config import MissingSecretError, credential, is_production


@pytest.fixture
def prod(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("RAILWAY_ENVIRONMENT", raising=False)


@pytest.fixture
def dev(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.delenv("RAILWAY_ENVIRONMENT", raising=False)


def test_railway_environment_counts_as_production(monkeypatch):
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.setenv("RAILWAY_ENVIRONMENT", "production")
    assert is_production() is True


def test_credential_uses_placeholder_only_in_dev(dev, monkeypatch):
    monkeypatch.delenv("XERO_CLIENT_SECRET", raising=False)
    assert credential("XERO_CLIENT_SECRET", "mock") == "mock"


def test_credential_refuses_placeholder_in_production(prod, monkeypatch):
    monkeypatch.delenv("XERO_CLIENT_SECRET", raising=False)
    with pytest.raises(MissingSecretError):
        credential("XERO_CLIENT_SECRET", "mock")


def test_credential_returns_real_value_in_production(prod, monkeypatch):
    monkeypatch.setenv("XERO_CLIENT_SECRET", "  real-secret  ")
    assert credential("XERO_CLIENT_SECRET", "mock") == "real-secret"


def test_erp_adapter_fails_fast_without_credentials_in_production(prod, monkeypatch):
    from src.erp.xero_adapter import XeroAdapter

    monkeypatch.delenv("XERO_CLIENT_ID", raising=False)
    with pytest.raises(MissingSecretError):
        XeroAdapter()


def test_session_secret_required_in_production(prod, monkeypatch):
    from src.portal.security import load_session_secret

    monkeypatch.delenv("SESSION_SECRET", raising=False)
    with pytest.raises(MissingSecretError):
        load_session_secret()


def test_token_encryption_rejects_malformed_key(dev, monkeypatch):
    from src.portal.database import _get_fernet

    monkeypatch.setenv("TOKEN_ENCRYPTION_KEY", "not-a-valid-fernet-key")
    with pytest.raises(MissingSecretError):
        _get_fernet()


def test_token_encryption_requires_some_secret_in_production(prod, monkeypatch):
    from src.portal.database import _get_fernet

    monkeypatch.delenv("TOKEN_ENCRYPTION_KEY", raising=False)
    monkeypatch.delenv("SESSION_SECRET", raising=False)
    with pytest.raises(MissingSecretError):
        _get_fernet()


def test_token_encryption_round_trips_with_valid_key(prod, monkeypatch):
    from src.portal.database import decrypt_token, encrypt_token

    monkeypatch.setenv("TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode())
    assert decrypt_token(encrypt_token("oauth-token")) == "oauth-token"


def test_production_never_falls_back_to_sqlite(prod, monkeypatch):
    import src.portal.database as database

    class BrokenPostgresEngine:
        class dialect:
            name = "postgresql"

        def dispose(self):
            raise AssertionError("must not dispose/replace the primary engine in production")

    def boom(_engine):
        raise ConnectionError("postgres unreachable")

    monkeypatch.setattr(database, "_database_initialized", False)
    monkeypatch.setattr(database, "_engine", BrokenPostgresEngine())
    monkeypatch.setattr(database.Base.metadata, "create_all", boom)
    with pytest.raises(ConnectionError):
        database.init_database()


@pytest.mark.parametrize("marker", ["RENDER", "KOYEB_APP_NAME", "FLY_APP_NAME", "SPACE_ID", "RAILWAY_ENVIRONMENT"])
def test_free_hosting_platforms_switch_on_production_mode(monkeypatch, marker):
    # Forgetting APP_ENV on a new host must not leave production safeguards off.
    from src.runtime_config import PLATFORM_MARKERS

    monkeypatch.delenv("APP_ENV", raising=False)
    for name in PLATFORM_MARKERS:
        monkeypatch.delenv(name, raising=False)
    assert is_production() is False
    monkeypatch.setenv(marker, "true")
    assert is_production() is True


def test_forged_saml_signature_is_rejected_outside_production(monkeypatch):
    # Previously a dev-only fallback accepted any 64-byte "signature" when not in production.
    from src.portal.saml_sso import _verify_saml_signature
    from src.runtime_config import PLATFORM_MARKERS

    monkeypatch.setenv("APP_ENV", "development")
    for name in PLATFORM_MARKERS:
        monkeypatch.delenv(name, raising=False)
    forged = (
        b'<samlp:Response xmlns:samlp="urn:oasis:names:tc:SAML:2.0:protocol">'
        b'<ds:Signature xmlns:ds="http://www.w3.org/2000/09/xmldsig#"><ds:SignatureValue>'
        + b"eHh4" * 40
        + b"</ds:SignatureValue></ds:Signature></samlp:Response>"
    )
    assert _verify_saml_signature(forged, "not-a-cert") is False


def test_public_url_and_cloudflare_client_ip(monkeypatch):
    from src.runtime_config import DEFAULT_PUBLIC_URL, client_ip, public_app_url

    monkeypatch.delenv("PUBLIC_APP_URL", raising=False)
    assert public_app_url() == DEFAULT_PUBLIC_URL
    monkeypatch.setenv("PUBLIC_APP_URL", "https://valucore.dpdns.org/")
    assert public_app_url() == "https://valucore.dpdns.org"

    headers = {"cf-connecting-ip": "1.2.3.4", "x-forwarded-for": "9.9.9.9, 10.0.0.1"}
    from src.runtime_config import PLATFORM_MARKERS

    monkeypatch.delenv("TRUST_CLOUDFLARE", raising=False)
    for name in PLATFORM_MARKERS:
        monkeypatch.delenv(name, raising=False)
    # No proxy in front: forwarded headers are the caller's own text, so the peer is used.
    assert client_ip(headers, "fallback") == "fallback"
    # Behind a platform router: the hop that router appended, never the client's first entry.
    monkeypatch.setenv("RENDER", "true")
    assert client_ip(headers, "fallback") == "10.0.0.1"
    monkeypatch.setenv("TRUST_CLOUDFLARE", "1")
    assert client_ip(headers, "fallback") == "1.2.3.4"
    assert client_ip({}, "fallback") == "fallback"


def test_pages_follow_configured_domain(monkeypatch):
    from fastapi.testclient import TestClient
    from app import app

    monkeypatch.setenv("PUBLIC_APP_URL", "https://valucore.dpdns.org")
    html = TestClient(app).get("/app").text
    assert "https://valucore.dpdns.org/" in html
    assert "valucore.onrender.com" not in html
