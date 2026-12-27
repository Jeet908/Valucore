"""The site itself emails customers whose payment failed or whose trial is ending: once each, and only who it should."""
from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import delete

import app as site_app
from src.portal import database
from src.portal.database import EmailToken, FirmMember, Subscription, User, init_database, utc_now
from src.workers import revenue_ops

START = utc_now()
Mail = tuple[str, str, str]
RAZORPAY = ("RAZORPAY_KEY_ID", "RAZORPAY_KEY_SECRET", "RAZORPAY_WEBHOOK_SECRET", "RAZORPAY_PLAN_ID_PRO")


@pytest.fixture(autouse=True)
def _nobody_else_is_due() -> None:
    init_database()
    with database.SessionLocal() as db:
        db.execute(delete(Subscription))
        db.commit()


@pytest.fixture
def outbox(monkeypatch: pytest.MonkeyPatch) -> list[Mail]:
    sent: list[Mail] = []
    monkeypatch.setenv("PUBLIC_APP_URL", "https://app.example")
    monkeypatch.setattr(revenue_ops, "email_delivery_configured", lambda: True)
    monkeypatch.setattr(revenue_ops, "send_email", lambda to, subject, body, **_: sent.append((to, subject, body)))
    for name in RAZORPAY:
        monkeypatch.setenv(name, "placeholder")
    return sent


def _customer(status: str, days_left: float | None, *, provider: str = "stripe", plan: str = "pro",
              google: bool = False) -> User:
    number = uuid.uuid4().hex
    with database.SessionLocal() as db:
        user = User(id=str(uuid.uuid4()), email=f"{number}@firm.example", email_verified=True,
                    google_subject=number if google else None)
        db.add(user)
        db.flush()
        db.add(Subscription(user_id=user.id, tenant_id=user.id, provider=provider, plan_key=plan, status=status,
                            current_period_end=None if days_left is None else START + timedelta(days=days_left)))
        db.commit()
    return user


def _trial(days_left: float, **details: object) -> User:
    return _customer("trialing", days_left, **{"provider": "trial", "plan": "free_trial", "google": True, **details})


def _on_day(day: float) -> dict[str, object]:
    with database.SessionLocal() as db:
        return revenue_ops.run_trial_expiry_and_dunning_cycle(db, now=START + timedelta(days=day))


def _written(moment: datetime) -> str:
    return f"{moment.day} {moment:%B %Y}"


def test_a_failed_payment_brings_one_email_and_the_end_of_the_plan_another(outbox: list[Mail]) -> None:
    user = _customer("past_due", 4)
    days = [day for day in range(60) if _on_day(day)["dunning_reminders_sent"]]
    assert days == [0, 4]
    assert [to for to, _, _ in outbox] == [user.email] * 2
    assert [subject for _, subject, _ in outbox] == ["Your Parvouch payment failed", "Your Parvouch plan has stopped"]
    assert f"stays active until {_written(START + timedelta(days=4))}" in outbox[0][2]


def test_the_end_of_the_plan_is_told_after_razorpay_gives_up(outbox: list[Mail]) -> None:
    user = _customer("past_due", 4, provider="razorpay")
    _on_day(0)
    with database.SessionLocal() as db:
        db.get(Subscription, user.id).status = "halted"
        db.commit()
    assert [day for day in range(1, 10) if _on_day(day)["dunning_reminders_sent"]] == [4]


@pytest.mark.parametrize(("provider", "place"), [
    ("stripe", "choose Manage Billing on your account page: https://app.example/app"),
    ("razorpay", "use the link in the email from Razorpay"),
])
def test_the_email_names_the_plan_and_where_to_fix_the_payment(outbox: list[Mail], provider: str, place: str) -> None:
    _customer("past_due", 4, provider=provider, plan="business")
    _on_day(0)
    _on_day(4)
    assert len(outbox) == 2
    assert all("(Firm plan)" in body and place in body for _, _, body in outbox)


@pytest.mark.parametrize("days_left", [None, -10])
def test_nobody_hears_of_a_plan_they_never_had_or_lost_long_ago(outbox: list[Mail], days_left: int | None) -> None:
    _customer("past_due", days_left)
    _on_day(0)
    assert outbox == []


def test_a_trial_brings_one_email_shortly_before_it_ends(outbox: list[Mail]) -> None:
    user = _trial(14)
    days = [day for day in range(30) if _on_day(day)["trial_reminders_sent"]]
    assert days == [11]
    (to, subject, body), = outbox
    ends = _written(START + timedelta(days=14))
    assert (to, subject) == (user.email, f"Your Parvouch trial ends on {ends}")
    assert "Free plan, with 1 valuation a month" in body and "https://app.example/pricing" in body
    assert "API" not in body and "Free_Trial" not in body


def test_nobody_is_asked_to_pay_before_online_payment_is_open(outbox: list[Mail], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RAZORPAY_WEBHOOK_SECRET")
    _trial(2)
    _on_day(0)
    (_, _, body), = outbox
    assert "/pricing" not in body and "choose a plan" not in body
    assert "Online payment is not open yet." in body and "reply to this email" in body
    assert "You will not be charged." in body and "Free plan, with 1 valuation a month" in body


@pytest.mark.parametrize(("contact", "reader"), [("help@firm.example", "help@firm.example"), ("", "site@firm.example")])
def test_replies_reach_the_owner(outbox: list[Mail], monkeypatch: pytest.MonkeyPatch, contact: str, reader: str) -> None:
    """Brevo may send from an address of its own, which nobody reads."""
    replies_go_to: list[str | None] = []
    monkeypatch.setenv("EMAIL_FROM", "Parvouch <site@firm.example>")
    monkeypatch.setenv("PUBLIC_SUPPORT_EMAIL", contact)
    monkeypatch.setattr(revenue_ops, "send_email", lambda *_, reply_to=None: replies_go_to.append(reply_to))
    _trial(2)
    _customer("past_due", 4)
    _on_day(0)
    assert replies_go_to == [reader, reader]


def test_a_trial_started_with_an_address_nobody_confirmed_brings_no_email(outbox: list[Mail]) -> None:
    """The quick trial takes any address, so it may belong to someone who never asked for anything."""
    _trial(2, google=False)
    _on_day(0)
    assert outbox == []


@pytest.mark.parametrize(("used", "emails"), [(True, 1), (False, 0)])
def test_a_link_from_an_email_confirms_the_address_once_it_is_used(outbox: list[Mail], used: bool, emails: int) -> None:
    user = _trial(2, google=False)
    with database.SessionLocal() as db:
        db.add(EmailToken(user_id=user.id, purpose="verify_email", token_hash=uuid.uuid4().hex, expires_at=START,
                          used_at=START if used else None))
        db.commit()
    _on_day(0)
    assert len(outbox) == emails


def test_company_sign_in_confirms_the_address(outbox: list[Mail]) -> None:
    _trial(2, google=False, provider="saml_sso")
    _on_day(0)
    assert len(outbox) == 1


def test_a_member_of_a_paying_firm_is_not_told_that_an_old_trial_ends(outbox: list[Mail]) -> None:
    owner, member = _customer("active", 20, plan="business"), _trial(2)
    with database.SessionLocal() as db:
        db.add(FirmMember(user_id=member.id, tenant_id=owner.id))
        db.commit()
    _on_day(0)
    assert outbox == []


def test_an_email_that_could_not_be_sent_is_tried_again(outbox: list[Mail], monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_: str, **__: str) -> None:
        raise RuntimeError("Transactional email delivery failed.")

    first, second = _customer("past_due", 4), _customer("past_due", 4)
    with monkeypatch.context() as down:
        down.setattr(revenue_ops, "send_email", broken)
        assert _on_day(0)["dunning_reminders_sent"] == 0
    assert _on_day(0)["dunning_reminders_sent"] == 2
    assert {to for to, _, _ in outbox} == {first.email, second.email}


def test_a_second_copy_of_the_site_does_not_send_it_too(outbox: list[Mail], monkeypatch: pytest.MonkeyPatch) -> None:
    """While Render replaces the site, the old and the new copy run side by side for a while."""
    def send_while_the_other_copy_looks(to: str, subject: str, body: str, **_: str) -> None:
        outbox.append((to, subject, body))
        assert len(outbox) == 1, "sent twice"
        _on_day(0)

    _customer("past_due", 4)
    monkeypatch.setattr(revenue_ops, "send_email", send_while_the_other_copy_looks)
    _on_day(0)
    assert len(outbox) == 1


def test_nothing_is_marked_as_sent_while_email_is_not_set_up(outbox: list[Mail], monkeypatch: pytest.MonkeyPatch) -> None:
    _customer("past_due", 4)
    with monkeypatch.context() as unset:
        unset.setattr(revenue_ops, "email_delivery_configured", lambda: False)
        assert _on_day(0)["dry_run_queued"] == 1
    assert _on_day(0)["dunning_reminders_sent"] == 1


def _run_hourly_work_once(monkeypatch: pytest.MonkeyPatch, chore: Callable[[], object]) -> None:
    def wait(seconds: int) -> None:
        if seconds == 3600:
            raise SystemExit

    def broken() -> None:
        raise OSError("disk is full")

    monkeypatch.setattr(site_app, "time", SimpleNamespace(sleep=wait))
    monkeypatch.setattr(site_app.jobs, "purge_expired_job_workspaces", broken)
    monkeypatch.setattr(site_app.enquiries, "send_waiting", broken)
    monkeypatch.setattr(revenue_ops, "send_due_reminders", chore)
    with pytest.raises(SystemExit):
        site_app._hourly_chores()


def test_the_sites_hourly_work_sends_the_reminders(outbox: list[Mail], monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.conftest import REAL_SEND_DUE_REMINDERS

    user = _customer("past_due", 4)
    _run_hourly_work_once(monkeypatch, REAL_SEND_DUE_REMINDERS)
    assert [to for to, _, _ in outbox] == [user.email]
