"""A firm that asks for a pilot or a quote is saved, and the owner hears about it."""
from __future__ import annotations

import base64
import json
import threading
from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from itsdangerous import TimestampSigner
from sqlalchemy import delete, select

import app as site_app
from src.portal import database, dependencies, enquiries, mailer
from src.portal.database import Enquiry, User, utc_now
from src.portal.security import SESSION_COOKIE, load_session_secret

URL = "/api/v1/enquiries"
send_waiting = enquiries.send_waiting
PILOT = {
    "kind": "pilot",
    "company_name": "Apex Advisory",
    "contact_email": "partner@apex.example",
    "team_size": "6 to 10",
    "accounting_system": "Tally",
}
QUOTE = {**PILOT, "kind": "quote", "company_name": "Meridian Valuers LLP"}


class _Answer:
    def __init__(self, status_code: int) -> None:
        self.status_code = status_code
        self.text = ""


@pytest.fixture
def outbox(monkeypatch) -> list[dict]:
    """Email is set up, and every message is caught here instead of being sent."""
    messages: list[dict] = []
    monkeypatch.setenv("BREVO_API_KEY", "test-key")
    monkeypatch.setenv("EMAIL_FROM", "Parvouch <site@valucore.example>")
    monkeypatch.setenv("PUBLIC_SUPPORT_EMAIL", "owner@valucore.example")
    monkeypatch.setattr(mailer.httpx, "post", lambda _url, **sent: messages.append(sent["json"]) or _Answer(201))
    monkeypatch.setattr(mailer, "sleep", lambda _seconds: None)
    return messages


@pytest.fixture(scope="module")
def database_url(tmp_path_factory) -> str:
    return f"sqlite:///{(tmp_path_factory.mktemp('enquiries') / 'site.sqlite3').as_posix()}"


@pytest.fixture
def visitor(database_url, monkeypatch) -> TestClient:
    """Someone on the site without an account, while nobody else has written or signed up."""
    database.configure_database(database_url)
    database.init_database()
    with database.SessionLocal() as db:
        db.execute(delete(Enquiry))
        db.execute(delete(User))
        db.commit()
    monkeypatch.setattr(dependencies, "_RATE_LIMIT_WINDOWS", {})
    # Loading the site also starts its hourly work, which must not send a request before the test does.
    monkeypatch.setattr(enquiries, "send_waiting", lambda: 0)
    return TestClient(site_app.app)


def _saved() -> list[Enquiry]:
    with database.SessionLocal() as db:
        return list(db.scalars(select(Enquiry).order_by(Enquiry.created_at)))


def _email_is_down(monkeypatch) -> None:
    monkeypatch.setattr(mailer.httpx, "post", lambda _url, **_sent: _Answer(500))


def _an_hour_passes() -> None:
    with database.SessionLocal() as db:
        for enquiry in db.scalars(select(Enquiry)):
            enquiry.created_at = enquiry.created_at - timedelta(hours=1)
        db.commit()


def test_a_firm_without_an_account_can_send_a_request(visitor, outbox):
    answer = visitor.post(URL, json=PILOT)
    assert answer.status_code == 201
    assert answer.json() == {"status": "received"}
    [saved] = _saved()
    assert {name: getattr(saved, name) for name in PILOT} == PILOT
    assert saved.account_email is None


def test_the_owner_gets_it_by_email_and_a_reply_goes_to_the_firm(visitor, outbox):
    visitor.post(URL, json=PILOT)
    [message] = outbox
    assert message["to"] == [{"email": "owner@valucore.example"}]
    assert message["replyTo"] == {"email": "partner@apex.example"}
    assert message["subject"] == "Pilot request from Apex Advisory"
    for detail in ("Apex Advisory", "partner@apex.example", "6 to 10", "Tally", "14-day pilot"):
        assert detail in message["textContent"]
    assert _saved()[0].emailed_at is not None


def test_a_quote_request_is_named_as_one(visitor, outbox):
    visitor.post(URL, json=QUOTE)
    assert outbox[0]["subject"] == "Quote request from Meridian Valuers LLP"
    assert "Enterprise quote" in outbox[0]["textContent"]
    assert "pilot" not in outbox[0]["textContent"].lower()


@pytest.mark.parametrize("contact", [None, "", "not an address"])
def test_without_a_contact_address_it_goes_to_the_address_the_site_sends_from(visitor, outbox, monkeypatch, contact):
    if contact is None:
        monkeypatch.delenv("PUBLIC_SUPPORT_EMAIL")
    else:
        monkeypatch.setenv("PUBLIC_SUPPORT_EMAIL", contact)
    visitor.post(URL, json=PILOT)
    assert outbox[0]["to"] == [{"email": "site@valucore.example"}]


def test_a_request_is_kept_when_its_email_fails(visitor, outbox, monkeypatch, caplog):
    _email_is_down(monkeypatch)
    assert visitor.post(URL, json=PILOT).status_code == 201
    [saved] = _saved()
    assert saved.emailed_at is None
    assert saved.id in caplog.text
    assert "partner@apex.example" not in caplog.text and "Apex Advisory" not in caplog.text


def test_a_waiting_request_is_emailed_later_and_only_once(visitor, outbox, monkeypatch):
    working = mailer.httpx.post
    _email_is_down(monkeypatch)
    visitor.post(URL, json=PILOT)
    _an_hour_passes()
    assert send_waiting() == 0
    monkeypatch.setattr(mailer.httpx, "post", working)
    assert send_waiting() == 1
    assert [message["subject"] for message in outbox] == ["Pilot request from Apex Advisory"]
    assert send_waiting() == 0
    assert len(outbox) == 1


def test_a_request_that_is_being_sent_right_now_is_left_alone(visitor, outbox, monkeypatch):
    working = mailer.httpx.post
    _email_is_down(monkeypatch)
    visitor.post(URL, json=PILOT)
    monkeypatch.setattr(mailer.httpx, "post", working)
    assert send_waiting() == 0


@pytest.mark.parametrize("refused, batch, sent", [
    ("Apex", 1, "Quote request from Meridian Valuers LLP"),
    ("Meridian", 2, "Pilot request from Apex Advisory"),
])
def test_one_refused_message_does_not_hold_up_the_rest(visitor, outbox, monkeypatch, refused, batch, sent):
    working = mailer.httpx.post
    monkeypatch.setattr(enquiries, "RETRY_BATCH", batch)
    _email_is_down(monkeypatch)
    visitor.post(URL, json=PILOT)
    visitor.post(URL, json=QUOTE)
    _an_hour_passes()
    monkeypatch.setattr(mailer.httpx, "post", lambda url, **message: (
        _Answer(400) if refused in message["json"]["subject"] else working(url, **message)))
    assert send_waiting() == 1
    assert [message["subject"] for message in outbox] == [sent]


def test_a_request_is_kept_while_email_is_not_set_up(visitor, outbox, monkeypatch):
    monkeypatch.delenv("BREVO_API_KEY")
    assert visitor.post(URL, json=PILOT).status_code == 201
    _an_hour_passes()
    assert send_waiting() == 0
    assert outbox == []
    monkeypatch.setenv("BREVO_API_KEY", "test-key")
    assert send_waiting() == 1


def _sign_in(client: TestClient, email: str) -> str:
    """Sign in as a new account and return the token its page sends with each request."""
    with database.SessionLocal() as db:
        db.add(User(id="account-1", email=email, email_verified=True, session_version=0))
        db.commit()
    _start_session(client, {"user_id": "account-1", "session_version": 0, "csrf_token": "page-token"})
    client.cookies.set("marketlens_csrf", "page-token")
    return "page-token"


def _start_session(client: TestClient, session: dict) -> None:
    signer = TimestampSigner(load_session_secret())
    client.cookies.set(SESSION_COOKIE, signer.sign(base64.b64encode(json.dumps(session).encode())).decode())


def test_a_signed_in_request_names_the_account(visitor, outbox):
    token = _sign_in(visitor, "login@apex.example")
    assert visitor.post(URL, json=PILOT, headers={"X-CSRF-Token": token}).status_code == 201
    assert _saved()[0].account_email == "login@apex.example"
    assert "login@apex.example" in outbox[0]["textContent"]


def test_a_signed_in_request_must_come_from_the_page(visitor, outbox):
    _sign_in(visitor, "login@apex.example")
    assert visitor.post(URL, json=PILOT).status_code == 403
    assert _saved() == [] and outbox == []


def test_someone_who_used_the_free_run_can_still_ask(visitor, outbox):
    with database.SessionLocal() as db:
        db.add(User(id="guest_1", email="guest_1@guest.valucore.local", email_verified=True, session_version=1))
        db.commit()
    _start_session(visitor, {"user_id": "guest_1", "session_version": 1, "is_guest": True})
    assert visitor.post(URL, json=PILOT).status_code == 201
    assert _saved()[0].account_email is None
    assert "guest.valucore.local" not in outbox[0]["textContent"]


@pytest.mark.parametrize("change", [
    {"contact_email": "not-an-address"},
    {"contact_email": "partner@apex"},
    {"contact_email": "partner@@apex.example"},
    {"contact_email": "partner one@apex.example"},
    {"contact_email": "partner@apex.example, other@apex.example"},
    {"contact_email": "partner,other@apex.example"},
    {"contact_email": "partner@apex.example\r\nBcc: other@apex.example"},
    {"company_name": "   "},
])
def test_a_request_nobody_could_answer_is_refused_in_plain_words(visitor, outbox, change):
    answer = visitor.post(URL, json={**PILOT, **change})
    assert answer.status_code == 422
    assert isinstance(answer.json()["detail"], str)
    assert _saved() == [] and outbox == []


def test_an_unknown_kind_of_request_is_refused(visitor, outbox):
    assert visitor.post(URL, json={**PILOT, "kind": "refund"}).status_code == 422
    assert _saved() == []


@pytest.mark.parametrize("typed, kept", [
    ("  Apex   Advisory ", "Apex Advisory"),
    ("Apex\r\nBcc: other@apex.example", "Apex Bcc: other@apex.example"),
    ("Apex\x00 Advisory\x1b", "Apex Advisory"),
    ("<b>Apex</b> & Sons", "<b>Apex</b> & Sons"),
    ("\u0995\u09cd\u200c\u09b7\u09bf\u09a4\u09bf Valuers", "\u0995\u09cd\u200c\u09b7\u09bf\u09a4\u09bf Valuers"),
])
def test_a_typed_name_stays_on_one_line(visitor, outbox, typed, kept):
    assert visitor.post(URL, json={**PILOT, "company_name": typed}).status_code == 201
    assert _saved()[0].company_name == kept
    assert outbox[0]["subject"] == f"Pilot request from {kept}"


def test_one_network_cannot_flood_the_owner(visitor, outbox):
    answers = [visitor.post(URL, json=PILOT) for _ in range(enquiries.REQUESTS_PER_HOUR + 1)]
    assert [answer.status_code for answer in answers] == [201] * enquiries.REQUESTS_PER_HOUR + [429]
    assert isinstance(answers[-1].json()["detail"], str)
    assert len(_saved()) == len(outbox) == enquiries.REQUESTS_PER_HOUR


def test_the_sender_is_answered_before_the_email_goes_out(visitor, outbox, monkeypatch):
    """A slow email service must not keep the sender waiting: their request is already saved."""
    order: list[str] = []
    monkeypatch.setattr(mailer.httpx, "post", lambda _url, **_sent: order.append("email") or _Answer(201))

    async def site(scope, receive, send) -> None:
        async def note(message) -> None:
            if message["type"] == "http.response.body" and not message.get("more_body"):
                order.append("answer")
            await send(message)
        await site_app.app(scope, receive, note)

    assert TestClient(site).post(URL, json=PILOT).status_code == 201
    assert order == ["answer", "email"]
    assert _saved()[0].emailed_at is not None


def test_the_owner_hears_at_once_when_email_only_fails_for_a_moment(visitor, outbox, monkeypatch):
    working, hiccups = mailer.httpx.post, [_Answer(503)]
    monkeypatch.setattr(mailer.httpx, "post", lambda url, **message: (
        hiccups.pop() if hiccups else working(url, **message)))
    assert visitor.post(URL, json=PILOT).status_code == 201
    assert len(outbox) == 1
    assert _saved()[0].emailed_at is not None


def test_a_network_that_used_up_its_free_runs_can_still_ask(visitor, outbox):
    while dependencies._allow_guest_ip("testclient"):
        pass
    assert visitor.post(URL, json=PILOT).status_code == 201


def test_a_refused_address_does_not_use_up_the_allowance(visitor, outbox):
    for _ in range(enquiries.REQUESTS_PER_HOUR + 1):
        assert visitor.post(URL, json={**PILOT, "contact_email": "partner@apex"}).status_code == 422
    assert visitor.post(URL, json=PILOT).status_code == 201


def test_no_quote_is_made_up_on_the_spot(visitor):
    assert visitor.post("/api/v1/billing/enterprise/quote", json=PILOT).status_code == 404


def test_waiting_requests_are_tried_every_hour_even_if_the_clean_up_fails(monkeypatch):
    waits, tried = [], []

    def wait(seconds: int) -> None:
        waits.append(seconds)
        if len(waits) == 3:
            raise SystemExit

    def broken() -> None:
        raise OSError("disk is full")

    monkeypatch.setattr(site_app, "time", SimpleNamespace(sleep=wait))
    monkeypatch.setattr(site_app.jobs, "purge_expired_job_workspaces", broken)
    monkeypatch.setattr(site_app.enquiries, "send_waiting", lambda: tried.append(utc_now()))
    with pytest.raises(SystemExit):
        site_app._hourly_chores()
    assert waits[1:] == [3600, 3600]
    assert len(tried) == 2


def test_the_hourly_work_is_running():
    assert "hourly-chores" in {thread.name for thread in threading.enumerate()}


def test_the_privacy_notice_covers_what_the_form_collects(visitor):
    notice = visitor.get("/privacy").text
    assert "pilot or a quote" in notice
