"""Transactional email over Brevo's HTTPS API, with SMTP kept as the fallback."""
import httpx
import pytest

from src.portal import mailer

EMAIL_VARS = (
    "BREVO_API_KEY", "EMAIL_FROM", "SMTP_HOST", "SMTP_FROM",
    "SMTP_USERNAME", "SMTP_PASSWORD", "SMTP_PORT", "SMTP_USE_SSL",
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in EMAIL_VARS:
        monkeypatch.delenv(name, raising=False)


class _Response:
    def __init__(self, status_code: int, text: str = "") -> None:
        self.status_code = status_code
        self.text = text


def test_brevo_counts_as_configured_without_smtp(monkeypatch):
    assert not mailer.email_delivery_configured()
    monkeypatch.setenv("BREVO_API_KEY", "test-key")
    assert not mailer.email_delivery_configured()  # no sender yet
    monkeypatch.setenv("EMAIL_FROM", "ValuCore <hello@example.com>")
    assert mailer.email_delivery_configured()


def test_brevo_posts_the_message(monkeypatch):
    monkeypatch.setenv("BREVO_API_KEY", "test-key")
    monkeypatch.setenv("EMAIL_FROM", "ValuCore <hello@example.com>")
    calls = []
    monkeypatch.setattr(mailer.httpx, "post", lambda url, **kw: calls.append((url, kw)) or _Response(201))

    mailer.send_email("client@example.com", "Verify your email", "Click the link.")

    url, kwargs = calls[0]
    assert url == mailer.BREVO_SEND_URL
    assert kwargs["headers"]["api-key"] == "test-key"
    assert kwargs["json"] == {
        "sender": {"email": "hello@example.com", "name": "ValuCore"},
        "to": [{"email": "client@example.com"}],
        "subject": "Verify your email",
        "textContent": "Click the link.",
    }


def test_bare_sender_address_and_smtp_from_fallback(monkeypatch):
    monkeypatch.setenv("BREVO_API_KEY", "test-key")
    monkeypatch.setenv("SMTP_FROM", "hello@example.com")
    calls = []
    monkeypatch.setattr(mailer.httpx, "post", lambda url, **kw: calls.append(kw) or _Response(201))
    mailer.send_email("client@example.com", "s", "b")
    assert calls[0]["json"]["sender"] == {"email": "hello@example.com"}


@pytest.mark.parametrize("outcome", [_Response(400, '{"code":"unauthorized"}'), httpx.ConnectError("down")])
def test_brevo_failure_raises(monkeypatch, outcome):
    monkeypatch.setenv("BREVO_API_KEY", "test-key")
    monkeypatch.setenv("EMAIL_FROM", "hello@example.com")

    def fake_post(_url, **_kw):
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(mailer.httpx, "post", fake_post)
    with pytest.raises(RuntimeError, match="delivery failed"):
        mailer.send_email("client@example.com", "s", "b")


def test_brevo_is_told_where_replies_go(monkeypatch):
    monkeypatch.setenv("BREVO_API_KEY", "test-key")
    monkeypatch.setenv("EMAIL_FROM", "hello@example.com")
    calls = []
    monkeypatch.setattr(mailer.httpx, "post", lambda url, **kw: calls.append(kw) or _Response(201))
    mailer.send_email("owner@example.com", "s", "b", reply_to="firm@example.com")
    assert calls[0]["json"]["replyTo"] == {"email": "firm@example.com"}


def test_smtp_still_used_without_brevo_key(monkeypatch):
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_FROM", "hello@example.com")
    monkeypatch.setattr(mailer.httpx, "post", lambda *_a, **_k: pytest.fail("Brevo must not be called"))
    sent = []

    class FakeSMTP:
        def __init__(self, *_a, **_k): pass
        def __enter__(self): return self
        def __exit__(self, *_a): return False
        def starttls(self, **_k): pass
        def send_message(self, message): sent.append((message["To"], message["Reply-To"]))

    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)
    mailer.send_email("client@example.com", "s", "b")
    mailer.send_email("owner@example.com", "s", "b", reply_to="firm@example.com")
    assert sent == [("client@example.com", None), ("owner@example.com", "firm@example.com")]
