"""Firm accounts: invites, seats, shared plan and quota, client folders, isolation."""
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import app
from src.portal import database
from src.portal.database import FirmInvite, Job, Subscription, User, utc_now
from src.portal.plans import effective_plan, reserve_job
from tests.test_saas_access import client, register_and_sign_in  # noqa: F401  (fixture)


def _subscribe(user_id: str, plan_key: str = "business") -> None:
    with database.SessionLocal() as db:
        db.add(Subscription(
            user_id=user_id, tenant_id=user_id, plan_key=plan_key, status="active",
            current_period_end=utc_now() + timedelta(days=30),
        ))
        db.commit()


def _invite(owner: TestClient, csrf: str, email: str):
    return owner.post("/api/v1/firm/invites", headers={"X-CSRF-Token": csrf}, json={"email": email})


def _token(response) -> str:
    return parse_qs(urlparse(response.json()["invite_link"]).query)["firm_invite"][0]


@pytest.fixture
def firm(client):  # noqa: F811
    owner_csrf, owner_id = register_and_sign_in(client, "owner@firm.example")
    _subscribe(owner_id)
    member = TestClient(app)
    member_csrf, member_id = register_and_sign_in(member, "member@firm.example")
    invite = _invite(client, owner_csrf, "Member@Firm.example")
    assert invite.status_code == 201, invite.text
    accepted = member.post(
        "/api/v1/firm/invites/accept", headers={"X-CSRF-Token": member_csrf}, json={"token": _token(invite)}
    )
    assert accepted.status_code == 200, accepted.text
    yield {"owner": client, "owner_csrf": owner_csrf, "owner_id": owner_id,
           "member": member, "member_csrf": member_csrf, "member_id": member_id}
    member.close()


def test_member_shares_owner_plan_and_pooled_quota(firm):
    with database.SessionLocal() as db:
        assert effective_plan(db, firm["member_id"])[0] == "business"
        member = db.get(User, firm["member_id"])
        job = reserve_job(db, member, "file_upload", Path("private/firm-job"))
        assert job.tenant_id == firm["owner_id"]
    summary = firm["owner"].get("/api/v1/firm").json()
    assert {m["email"] for m in summary["members"]} == {"owner@firm.example", "member@firm.example"}
    assert summary["seats"] == {"used": 2, "limit": 5}


def test_pooled_quota_blocks_member_when_firm_allowance_is_used(firm, monkeypatch):
    monkeypatch.setenv("BUSINESS_MONTHLY_VALUATIONS", "1")
    with database.SessionLocal() as db:
        reserve_job(db, db.get(User, firm["owner_id"]), "file_upload", Path("private/owner-job"))
        with pytest.raises(HTTPException) as error:
            reserve_job(db, db.get(User, firm["member_id"]), "file_upload", Path("private/member-job"))
    assert error.value.status_code == 429


def test_invite_needs_firm_plan_and_respects_seats(client, monkeypatch):  # noqa: F811
    csrf, owner_id = register_and_sign_in(client, "solo@firm.example")
    assert _invite(client, csrf, "a@firm.example").status_code == 403
    monkeypatch.setitem(__import__("src.portal.plans", fromlist=["FIRM_SEATS"]).FIRM_SEATS, "business", 2)
    _subscribe(owner_id)
    assert _invite(client, csrf, "a@firm.example").status_code == 201
    assert _invite(client, csrf, "a@firm.example").status_code == 409  # already pending
    full = _invite(client, csrf, "b@firm.example")
    assert full.status_code == 409 and "seats" in full.json()["detail"]


def test_invite_only_works_for_the_invited_email_and_once(client):  # noqa: F811
    csrf, owner_id = register_and_sign_in(client, "boss@firm.example")
    _subscribe(owner_id)
    token = _token(_invite(client, csrf, "right@firm.example"))
    stranger = TestClient(app)
    s_csrf, _ = register_and_sign_in(stranger, "wrong@firm.example")
    denied = stranger.post("/api/v1/firm/invites/accept", headers={"X-CSRF-Token": s_csrf}, json={"token": token})
    assert denied.status_code == 403
    right = TestClient(app)
    r_csrf, _ = register_and_sign_in(right, "right@firm.example")
    ok = right.post("/api/v1/firm/invites/accept", headers={"X-CSRF-Token": r_csrf}, json={"token": token})
    assert ok.status_code == 200
    again = right.post("/api/v1/firm/invites/accept", headers={"X-CSRF-Token": r_csrf}, json={"token": token})
    assert again.status_code == 404
    stranger.close()
    right.close()


def test_expired_invite_is_rejected(client):  # noqa: F811
    csrf, owner_id = register_and_sign_in(client, "exp@firm.example")
    _subscribe(owner_id)
    token = _token(_invite(client, csrf, "late@firm.example"))
    with database.SessionLocal() as db:
        db.query(FirmInvite).update({FirmInvite.expires_at: utc_now() - timedelta(minutes=1)})
        db.commit()
    late = TestClient(app)
    l_csrf, _ = register_and_sign_in(late, "late@firm.example")
    assert late.post("/api/v1/firm/invites/accept", headers={"X-CSRF-Token": l_csrf}, json={"token": token}).status_code == 404
    late.close()


def test_members_cannot_manage_and_removal_revokes_access(firm):
    member, m_csrf = firm["member"], firm["member_csrf"]
    assert _invite(member, m_csrf, "x@firm.example").status_code == 403
    folder = member.post("/api/v1/folders", headers={"X-CSRF-Token": m_csrf}, json={"name": "Sharma Precision"})
    assert folder.status_code == 201
    assert [f["name"] for f in firm["owner"].get("/api/v1/folders").json()["folders"]] == ["Sharma Precision"]
    removed = firm["owner"].delete(f"/api/v1/firm/members/{firm['member_id']}", headers={"X-CSRF-Token": firm["owner_csrf"]})
    assert removed.status_code == 200
    assert member.get("/api/v1/folders").json()["folders"] == []


def test_folders_file_jobs_and_stay_inside_the_firm(firm, client):  # noqa: F811
    owner, csrf = firm["owner"], firm["owner_csrf"]
    folder_id = owner.post("/api/v1/folders", headers={"X-CSRF-Token": csrf}, json={"name": "  Mehta   Textiles "}).json()["id"]
    dup = owner.post("/api/v1/folders", headers={"X-CSRF-Token": csrf}, json={"name": "mehta textiles"})
    assert dup.status_code == 409
    with database.SessionLocal() as db:
        job = Job(tenant_id=firm["owner_id"], user_id=firm["member_id"], kind="file_upload", status="succeeded", workspace_path="x")
        db.add(job)
        db.commit()
        job_id = job.id
    filed = firm["member"].put(f"/api/v1/jobs/{job_id}/folder", headers={"X-CSRF-Token": firm["member_csrf"]}, json={"folder_id": folder_id})
    assert filed.status_code == 200
    listed = owner.get(f"/api/v1/jobs?folder_id={folder_id}").json()["jobs"]
    assert [j["job_id"] for j in listed] == [job_id]
    assert owner.get("/api/v1/folders").json()["folders"][0] == {
        **owner.get("/api/v1/folders").json()["folders"][0], "name": "Mehta Textiles", "valuations": 1,
    }

    outsider = TestClient(app)
    o_csrf, _ = register_and_sign_in(outsider, "outsider@else.example")
    assert outsider.put(f"/api/v1/jobs/{job_id}/folder", headers={"X-CSRF-Token": o_csrf}, json={"folder_id": None}).status_code == 404
    assert outsider.delete(f"/api/v1/folders/{folder_id}", headers={"X-CSRF-Token": o_csrf}).status_code == 404
    outsider.close()

    deleted = owner.delete(f"/api/v1/folders/{folder_id}", headers={"X-CSRF-Token": csrf}).json()
    assert deleted == {"deleted": True, "unfiled_valuations": 1}


def test_upload_rejects_a_folder_from_another_firm(firm):
    folder_id = firm["owner"].post("/api/v1/folders", headers={"X-CSRF-Token": firm["owner_csrf"]}, json={"name": "Client A"}).json()["id"]
    outsider = TestClient(app)
    o_csrf, o_id = register_and_sign_in(outsider, "other@else.example")
    _subscribe(o_id, "pro")
    response = outsider.post(
        "/api/v1/model/generate-pack",
        headers={"X-CSRF-Token": o_csrf},
        data={"client_folder_id": folder_id},
        files={"file": ("s.xlsx", b"data", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert response.status_code == 404
    outsider.close()


def test_state_changes_need_csrf(firm):
    assert firm["owner"].post("/api/v1/folders", json={"name": "No token"}).status_code in (401, 403)
