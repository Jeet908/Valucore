"""Public report verification: anyone holding a ValuCore report can check it, no account needed."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

import os

from src.runtime_config import on_managed_platform

from .dependencies import _allow_guest_ip
from .database import get_db
from .report_fingerprints import is_sha256, look_up

router = APIRouter(prefix="/api/v1/verify", tags=["verify"])

LOOKUPS_PER_WINDOW = 30
WINDOW_SECONDS = 600


class VerifyRequest(BaseModel):
    sha256: str = Field(min_length=64, max_length=64)


def _visitor(request: Request) -> str:
    """An address the client cannot choose, for the lookup budget.

    Behind Cloudflare the shared helper trusts CF-Connecting-IP. Behind a hosting
    platform's router the last X-Forwarded-For entry is the one that router appended.
    Anywhere else (a published port, local runs) the header is the caller's own text,
    so the socket peer is used.
    """
    peer = request.client.host if request.client else "unknown"
    if os.environ.get("TRUST_CLOUDFLARE", "").strip() == "1":
        cf_ip = (request.headers.get("cf-connecting-ip") or "").strip()
        if cf_ip:
            return cf_ip
        # No Cloudflare header: fall through to the platform rule, never the first forwarded hop.
    if not on_managed_platform():
        return peer
    hops = [h.strip() for h in (request.headers.get("x-forwarded-for") or "").split(",") if h.strip()]
    return hops[-1] if hops else peer


@router.post("/report")
def verify_report(payload: VerifyRequest, request: Request, db: Session = Depends(get_db)) -> dict:
    """Match a file's SHA-256 (worked out in the browser) or an audit certificate ID."""
    visitor = _visitor(request)
    if not _allow_guest_ip(f"verify:{visitor}", limit=LOOKUPS_PER_WINDOW, window_sec=WINDOW_SECONDS):
        raise HTTPException(status_code=429, detail="Too many checks. Try again in a few minutes.")
    value = payload.sha256.strip().lower()
    if not is_sha256(value):
        raise HTTPException(status_code=400, detail="That is not a SHA-256 fingerprint.")
    return look_up(db, value)
