"""ERP Board Pack email goes only to a verified account whose plan includes ERP sync."""
from datetime import timedelta

import pytest

from src.portal import database
from src.portal.database import FirmMember, Subscription, User, utc_now
from src.workers.erp_sync_tasks import board_pack_recipient


@pytest.fixture
def session(tmp_path):
    database.configure_database(f"sqlite:///{(tmp_path / 'bp.sqlite3').as_posix()}")
    database.init_database()
    with database.SessionLocal() as db:
        yield db


def _user(db, user_id: str, email: str, verified: bool = True, org_id: str | None = None) -> User:
    user = User(id=user_id, email=email, email_verified=verified, org_id=org_id)
    db.add(user)
    db.commit()
    return user


def _subscribe(db, user_id: str, plan_key: str = "business") -> None:
    db.add(Subscription(user_id=user_id, tenant_id=user_id, plan_key=plan_key, status="active",
                        current_period_end=utc_now() + timedelta(days=30)))
    db.commit()


def test_verified_owner_with_erp_plan_receives_it(session):
    _user(session, "t1", "owner@firm.example")
    _subscribe(session, "t1")
    assert board_pack_recipient(session, "t1") == "owner@firm.example"


def test_unverified_owner_gets_nothing(session):
    _user(session, "t1", "owner@firm.example", verified=False)
    _subscribe(session, "t1")
    assert board_pack_recipient(session, "t1") is None


def test_owner_on_free_plan_gets_nothing(session):
    _user(session, "t1", "owner@firm.example")
    assert board_pack_recipient(session, "t1") is None


def test_placeholder_sync_user_is_never_a_recipient(session):
    _user(session, "t1", "erp_t1@enterprise.internal")
    _subscribe(session, "t1")
    assert board_pack_recipient(session, "t1") is None


def test_unknown_tenant_has_no_fallback_address(session):
    assert board_pack_recipient(session, "missing") is None


def _join_firm(db, user_id: str, firm_tenant_id: str) -> None:
    db.add(FirmMember(user_id=user_id, tenant_id=firm_tenant_id))
    db.commit()


def test_new_firms_plan_cannot_authorise_old_tenants_email(session):
    _user(session, "t1", "solo@example.com")  # connected an ERP while on the free plan
    _user(session, "f2", "boss@other.example")
    _subscribe(session, "f2")
    _join_firm(session, "t1", "f2")
    assert board_pack_recipient(session, "t1") is None


def test_user_who_left_for_another_firm_no_longer_receives_it(session):
    _user(session, "t1", "solo@example.com")
    _subscribe(session, "t1")
    _user(session, "f2", "boss@other.example")
    _join_firm(session, "t1", "f2")
    assert board_pack_recipient(session, "t1") is None


def test_org_account_billed_elsewhere_is_skipped(session):
    _user(session, "t1", "owner@firm.example", verified=False)
    _subscribe(session, "t1")
    _user(session, "m1", "member@firm.example", org_id="t1")
    _user(session, "f2", "boss@other.example")
    _subscribe(session, "f2")
    _join_firm(session, "m1", "f2")
    assert board_pack_recipient(session, "t1") is None


def test_owner_preferred_over_other_org_members(session):
    _user(session, "m1", "member@firm.example", org_id="t1")
    _subscribe(session, "m1")
    _user(session, "t1", "owner@firm.example")
    _subscribe(session, "t1")
    assert board_pack_recipient(session, "t1") == "owner@firm.example"
