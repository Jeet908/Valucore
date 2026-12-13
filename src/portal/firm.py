"""
Firm accounts and client folders.

A firm is a tenant whose id is the owner's user id. The owner (on a plan with
team accounts) invites colleagues by email; members share the owner's plan, a
pooled monthly allowance, and every valuation and client folder in the firm.
"""
from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .auth import EMAIL_PATTERN, _public_base_url
from .database import ClientFolder, FirmInvite, FirmMember, Job, User, get_db, utc_now
from .dependencies import AuthContext, authenticate_request
from .mailer import email_delivery_configured, send_email
from .plans import effective_plan, has_plan_feature, seat_limit
from .security import check_csrf, email_token_hash, new_one_time_token

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1", tags=["firm"])
INVITE_TTL = timedelta(days=7)


class InviteRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)


class AcceptRequest(BaseModel):
    token: str = Field(min_length=16, max_length=256)


class FolderRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class FileJobRequest(BaseModel):
    folder_id: str | None = Field(default=None, max_length=36)


def _session_user(request: Request, db: Session) -> AuthContext:
    """Firm management needs a signed-in person, not a guest or an API key."""
    auth = authenticate_request(request, db=db)
    if auth.auth_type != "session":
        raise HTTPException(status_code=401, detail="Sign in to manage your firm.")
    return auth


def _mutating(request: Request, db: Session = Depends(get_db)) -> AuthContext:
    auth = _session_user(request, db)
    check_csrf(request)
    return auth


def _reading(request: Request, db: Session = Depends(get_db)) -> AuthContext:
    return _session_user(request, db)


def _is_expired(expires_at) -> bool:
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=utc_now().tzinfo)
    return expires_at <= utc_now()


def _pending_invites(db: Session, tenant_id: str) -> list[FirmInvite]:
    invites = db.scalars(
        select(FirmInvite).where(FirmInvite.tenant_id == tenant_id, FirmInvite.accepted_at.is_(None))
    ).all()
    return [invite for invite in invites if not _is_expired(invite.expires_at)]


def _members(db: Session, tenant_id: str) -> list[tuple[FirmMember, User]]:
    rows = db.execute(
        select(FirmMember, User).join(User, User.id == FirmMember.user_id).where(FirmMember.tenant_id == tenant_id)
    ).all()
    return [(member, user) for member, user in rows]


def _require_owner(db: Session, auth: AuthContext) -> None:
    membership = db.get(FirmMember, auth.user.id)
    is_owner = membership is not None and membership.role == "owner"
    is_solo = membership is None and auth.tenant_id == auth.user.id
    if not (is_owner or is_solo):
        raise HTTPException(status_code=403, detail="Only the firm owner can do this.")


def _ensure_owner_seat(db: Session, user: User) -> None:
    if db.get(FirmMember, user.id) is None:
        db.add(FirmMember(user_id=user.id, tenant_id=user.id, role="owner"))
        stored = db.get(User, user.id)
        stored.org_id = user.id


@router.get("/firm")
def get_firm(auth: AuthContext = Depends(_reading), db: Session = Depends(get_db)) -> dict[str, Any]:
    tenant_id = auth.tenant_id
    plan_key, _ = effective_plan(db, auth.user.id)
    membership = db.get(FirmMember, auth.user.id)
    role = membership.role if membership else "owner"
    members = _members(db, tenant_id)
    member_rows = [
        {"user_id": u.id, "email": u.email, "role": m.role, "joined_at": m.joined_at.isoformat()}
        for m, u in members
    ] or [{"user_id": auth.user.id, "email": auth.user.email, "role": "owner", "joined_at": None}]
    invites = _pending_invites(db, tenant_id) if role == "owner" else []
    return {
        "role": role,
        "team_enabled": has_plan_feature(plan_key, "team_accounts"),
        "seats": {"used": len(member_rows) + len(invites), "limit": seat_limit(plan_key)},
        "members": member_rows,
        "invites": [
            {"id": i.id, "email": i.email, "expires_at": i.expires_at.isoformat()} for i in invites
        ],
    }


@router.post("/firm/invites", status_code=201)
def invite_member(
    payload: InviteRequest,
    request: Request,
    auth: AuthContext = Depends(_mutating),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    _require_owner(db, auth)
    plan_key, _ = effective_plan(db, auth.user.id)
    if not has_plan_feature(plan_key, "team_accounts"):
        raise HTTPException(status_code=403, detail="Team accounts need the Firm plan.")
    email = payload.email.strip().lower()
    if not EMAIL_PATTERN.match(email):
        raise HTTPException(status_code=422, detail="Enter a valid email address.")
    tenant_id = auth.user.id
    existing = db.scalar(select(User).where(func.lower(User.email) == email))
    if existing is not None and db.get(FirmMember, existing.id) is not None:
        raise HTTPException(status_code=409, detail="That person already belongs to a firm.")
    pending = _pending_invites(db, tenant_id)
    if any(invite.email == email for invite in pending):
        raise HTTPException(status_code=409, detail="An invitation to that email is already pending.")
    seats_used = max(1, len(_members(db, tenant_id))) + len(pending)
    if seats_used >= seat_limit(plan_key):
        raise HTTPException(status_code=409, detail=f"All {seat_limit(plan_key)} seats on your plan are in use.")

    _ensure_owner_seat(db, auth.user)
    token, token_hash = new_one_time_token()
    invite = FirmInvite(
        tenant_id=tenant_id,
        email=email,
        token_hash=token_hash,
        invited_by=auth.user.id,
        expires_at=utc_now() + INVITE_TTL,
    )
    db.add(invite)
    db.commit()
    link = f"{_public_base_url(request)}/app?firm_invite={token}"
    emailed = False
    if email_delivery_configured():
        try:
            send_email(
                email,
                "You've been invited to a firm on ValuCore",
                f"{auth.user.email} invited you to join their firm on ValuCore.\n\n"
                f"Sign in or create an account with this email, then open this link. It expires in 7 days:\n\n{link}\n",
            )
            emailed = True
        except Exception:
            logger.warning("Firm invite email to a new member could not be sent.", exc_info=True)
    return {"id": invite.id, "email": email, "invite_link": link, "emailed": emailed}


@router.delete("/firm/invites/{invite_id}")
def cancel_invite(invite_id: str, auth: AuthContext = Depends(_mutating), db: Session = Depends(get_db)) -> dict[str, bool]:
    _require_owner(db, auth)
    invite = db.get(FirmInvite, invite_id)
    if invite is None or invite.tenant_id != auth.tenant_id or invite.accepted_at is not None:
        raise HTTPException(status_code=404, detail="Invitation not found.")
    db.delete(invite)
    db.commit()
    return {"cancelled": True}


@router.post("/firm/invites/accept")
def accept_invite(payload: AcceptRequest, auth: AuthContext = Depends(_mutating), db: Session = Depends(get_db)) -> dict[str, str]:
    invite = db.scalar(select(FirmInvite).where(FirmInvite.token_hash == email_token_hash(payload.token)))
    if invite is None or invite.accepted_at is not None or _is_expired(invite.expires_at):
        raise HTTPException(status_code=404, detail="This invitation is invalid or has expired.")
    user = db.get(User, auth.user.id)
    if user.email.strip().lower() != invite.email:
        raise HTTPException(status_code=403, detail="This invitation was sent to a different email address.")
    if db.get(FirmMember, user.id) is not None:
        raise HTTPException(status_code=409, detail="Leave your current firm before joining another.")
    db.add(FirmMember(user_id=user.id, tenant_id=invite.tenant_id, role="member"))
    user.org_id = invite.tenant_id
    invite.accepted_at = utc_now()
    db.commit()
    return {"tenant_id": invite.tenant_id, "role": "member"}


def _detach(db: Session, user_id: str) -> None:
    membership = db.get(FirmMember, user_id)
    if membership is not None:
        db.delete(membership)
    user = db.get(User, user_id)
    if user is not None:
        user.org_id = None


@router.delete("/firm/members/{user_id}")
def remove_member(user_id: str, auth: AuthContext = Depends(_mutating), db: Session = Depends(get_db)) -> dict[str, bool]:
    _require_owner(db, auth)
    if user_id == auth.user.id:
        raise HTTPException(status_code=422, detail="The owner cannot remove themselves.")
    membership = db.get(FirmMember, user_id)
    if membership is None or membership.tenant_id != auth.tenant_id:
        raise HTTPException(status_code=404, detail="Member not found.")
    _detach(db, user_id)
    db.commit()
    return {"removed": True}


@router.post("/firm/leave")
def leave_firm(auth: AuthContext = Depends(_mutating), db: Session = Depends(get_db)) -> dict[str, bool]:
    membership = db.get(FirmMember, auth.user.id)
    if membership is None or membership.role != "member":
        raise HTTPException(status_code=422, detail="Only members can leave a firm.")
    _detach(db, auth.user.id)
    db.commit()
    return {"left": True}


# ---- Client folders -------------------------------------------------------

def _folder_for_tenant(db: Session, folder_id: str, tenant_id: str) -> ClientFolder:
    folder = db.get(ClientFolder, folder_id)
    if folder is None or folder.tenant_id != tenant_id:
        raise HTTPException(status_code=404, detail="Client folder not found.")
    return folder


@router.get("/folders")
def list_folders(auth: AuthContext = Depends(_reading), db: Session = Depends(get_db)) -> dict[str, Any]:
    counts = dict(
        db.execute(
            select(Job.client_folder_id, func.count(Job.id))
            .where(Job.tenant_id == auth.tenant_id, Job.client_folder_id.is_not(None), Job.deleted_at.is_(None))
            .group_by(Job.client_folder_id)
        ).all()
    )
    folders = db.scalars(
        select(ClientFolder).where(ClientFolder.tenant_id == auth.tenant_id).order_by(ClientFolder.name)
    ).all()
    return {
        "folders": [
            {"id": f.id, "name": f.name, "valuations": int(counts.get(f.id, 0)), "created_at": f.created_at.isoformat()}
            for f in folders
        ]
    }


@router.post("/folders", status_code=201)
def create_folder(payload: FolderRequest, auth: AuthContext = Depends(_mutating), db: Session = Depends(get_db)) -> dict[str, str]:
    name = " ".join(payload.name.split())
    if not name:
        raise HTTPException(status_code=422, detail="Give the client folder a name.")
    clash = db.scalar(
        select(ClientFolder).where(ClientFolder.tenant_id == auth.tenant_id, func.lower(ClientFolder.name) == name.lower())
    )
    if clash is not None:
        raise HTTPException(status_code=409, detail="A client folder with that name already exists.")
    folder = ClientFolder(tenant_id=auth.tenant_id, name=name, created_by=auth.user.id)
    db.add(folder)
    db.commit()
    return {"id": folder.id, "name": folder.name}


@router.delete("/folders/{folder_id}")
def delete_folder(folder_id: str, auth: AuthContext = Depends(_mutating), db: Session = Depends(get_db)) -> dict[str, Any]:
    """Delete the folder only; its valuations stay and become unfiled."""
    folder = _folder_for_tenant(db, folder_id, auth.tenant_id)
    jobs = db.scalars(select(Job).where(Job.tenant_id == auth.tenant_id, Job.client_folder_id == folder.id)).all()
    for job in jobs:
        job.client_folder_id = None
    db.delete(folder)
    db.commit()
    return {"deleted": True, "unfiled_valuations": len(jobs)}


@router.put("/jobs/{job_id}/folder")
def file_job(job_id: str, payload: FileJobRequest, auth: AuthContext = Depends(_mutating), db: Session = Depends(get_db)) -> dict[str, Any]:
    job = db.get(Job, job_id)
    if job is None or job.tenant_id != auth.tenant_id or job.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Valuation not found.")
    if payload.folder_id is not None:
        _folder_for_tenant(db, payload.folder_id, auth.tenant_id)
    job.client_folder_id = payload.folder_id
    db.commit()
    return {"job_id": job.id, "folder_id": job.client_folder_id}


def validate_folder_for_upload(db: Session, folder_id: str | None, tenant_id: str) -> str | None:
    """Used by the upload route: an unknown or foreign folder is rejected."""
    if not folder_id:
        return None
    return _folder_for_tenant(db, folder_id, tenant_id).id
