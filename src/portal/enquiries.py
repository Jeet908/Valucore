"""Pilot and quote requests from the site's form. Anyone can send one, with or without an account.

Each request is saved first and then emailed to the site's owner. If that email fails the
request stays marked as waiting, and `send_waiting` tries again every hour.
"""
from __future__ import annotations

import logging
import re
from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from src.runtime_config import client_ip

from . import database
from .database import Enquiry, get_db, utc_now
from .dependencies import _allow_guest_ip, get_session_user
from .mailer import email_delivery_configured, owner_address, send_email
from .security import check_csrf

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1", tags=["enquiries"])

REQUESTS_PER_HOUR = 5
LONGEST_NAME = 200
LONGEST_EMAIL = 320
LONGEST_CHOICE = 80
RETRY_AFTER = timedelta(minutes=10)
RETRY_BATCH = 20
ASKED_FOR = {"pilot": "a 14-day pilot", "quote": "an Enterprise quote"}
# What a browser accepts in an email field, with a dot required in the domain. Stricter than
# the sign-up rule because this address becomes the Reply-To of the owner's email.
EMAIL = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
CONTROL_CHARACTERS = re.compile(r"[\x00-\x1f\x7f-\x9f]")


class EnquiryRequest(BaseModel):
    kind: Literal["pilot", "quote"]
    company_name: str = Field(max_length=LONGEST_NAME)
    contact_email: str = Field(max_length=LONGEST_EMAIL)
    team_size: str = Field(max_length=LONGEST_CHOICE)
    accounting_system: str = Field(max_length=LONGEST_CHOICE)


def _one_line(text: str) -> str:
    """Typed text on one line, so it is safe in an email's subject and in the database."""
    return " ".join(CONTROL_CHARACTERS.sub(" ", text).split())


def _details(payload: EnquiryRequest) -> dict[str, str]:
    """What was typed, tidied. Refuses a request the owner would have no way to answer."""
    details = {name: _one_line(value) for name, value in payload.model_dump().items()}
    if not details["company_name"]:
        raise HTTPException(status_code=422, detail="Enter the name of your firm.")
    if not EMAIL.fullmatch(details["contact_email"]):
        raise HTTPException(status_code=422, detail="Enter a valid email address, so we can reply to you.")
    return details


def _account_email(request: Request, db: Session) -> str | None:
    """The account the sender is signed in to, or None for a visitor."""
    try:
        user = get_session_user(request, db)
    except HTTPException:
        return None
    check_csrf(request)
    return user.email


def _message(enquiry: Enquiry) -> tuple[str, str]:
    """The subject and text that tell the owner about one request."""
    subject = f"{enquiry.kind.capitalize()} request from {enquiry.company_name}"
    text = (
        f"{enquiry.company_name} asked for {ASKED_FOR[enquiry.kind]} on the ValuCore site.\n\n"
        f"Firm: {enquiry.company_name}\n"
        f"Email: {enquiry.contact_email}\n"
        f"People who would use it: {enquiry.team_size}\n"
        f"Accounting software: {enquiry.accounting_system}\n"
        f"ValuCore account: {enquiry.account_email or 'none, they were not signed in'}\n"
        f"Sent: {enquiry.created_at:%d %B %Y, %H:%M} UTC\n\n"
        "Reply to this email to write to them. The site told them you would. "
        "Nothing has been switched on for them.\n"
    )
    return subject, text


def _email_owner(db: Session, enquiry: Enquiry) -> bool:
    """Tell the owner about one saved request. False if it has to wait."""
    if not email_delivery_configured():
        logger.warning("Request %s is saved but not emailed: email is not set up.", enquiry.id)
        return False
    subject, text = _message(enquiry)
    try:
        send_email(owner_address(), subject, text, reply_to=enquiry.contact_email)
    except Exception:
        # The request is already safe, so its sender must not be told that it failed.
        logger.exception("Request %s is saved, but its email failed. It will be tried again.", enquiry.id)
        return False
    enquiry.emailed_at = utc_now()
    db.commit()
    return True


def _email_saved(enquiry_id: str) -> None:
    """Email one request after its sender has been answered. If that fails, send_waiting() takes over."""
    with database.SessionLocal() as db:
        _email_owner(db, db.get(Enquiry, enquiry_id))


@router.post("/enquiries", status_code=201)
def send_enquiry(
    payload: EnquiryRequest, request: Request, after: BackgroundTasks, db: Session = Depends(get_db),
) -> dict[str, str]:
    """Save a pilot or quote request, answer its sender, and then email it to the site's owner."""
    enquiry = Enquiry(**_details(payload), account_email=_account_email(request, db))
    visitor = client_ip(request.headers, request.client.host if request.client else "unknown")
    if not _allow_guest_ip(f"enquiry:{visitor}", limit=REQUESTS_PER_HOUR, window_sec=3600):
        raise HTTPException(status_code=429, detail="Too many requests from your network. Please try again in an hour.")
    db.add(enquiry)
    db.commit()
    after.add_task(_email_saved, enquiry.id)
    return {"status": "received"}


def send_waiting() -> int:
    """Email the owner the saved requests whose first email failed. Returns how many went out.

    Newest first, so a few that are refused every time cannot hold up a new one.
    """
    with database.SessionLocal() as db:
        waiting = db.scalars(
            select(Enquiry)
            .where(Enquiry.emailed_at.is_(None), Enquiry.created_at < utc_now() - RETRY_AFTER)
            .order_by(Enquiry.created_at.desc())
            .limit(RETRY_BATCH)
        ).all()
        return sum(_email_owner(db, enquiry) for enquiry in waiting)
