from __future__ import annotations

import hashlib
import json
import logging
import os
from src.runtime_config import client_ip, is_production
import secrets
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, List, Optional

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from .database import APIKey, APIUsageEvent, User, get_api_key_by_hash, get_db, record_api_usage, utc_now

logger = logging.getLogger(__name__)
_RATE_LIMIT_LOCK = threading.Lock()
_RATE_LIMIT_WINDOWS: dict[str, list[float]] = {}
_REDIS_RL_CLIENT = None
_REDIS_RL_INIT_ATTEMPTED = False


def _allow_guest_ip(client_ip: str, limit: int = 5, window_sec: int = 3600) -> bool:
    """Sliding-window rate limit for unauthenticated guest valuation runs by IP."""
    key = f"guest_ip:{client_ip or 'unknown'}"
    now = time.time()
    r = _get_redis_rate_limiter()
    if r is not None:
        try:
            rkey = f"ml:ratelimit:{key}"
            member = f"{now}:{secrets.token_hex(4)}"
            pipe = r.pipeline()
            pipe.zremrangebyscore(rkey, 0, now - window_sec)
            pipe.zadd(rkey, {member: now})
            pipe.zcard(rkey)
            pipe.expire(rkey, window_sec + 5)
            _, _, count, _ = pipe.execute()
            if int(count) <= limit:
                return True
            # A denied attempt is not kept, so the set never grows past the limit
            # (plus requests in flight), however many attempts a visitor makes.
            # Redis has already decided: a failed cleanup must not turn this into an allow.
            try:
                r.zrem(rkey, member)
            except Exception:
                logger.warning("Could not drop a denied rate-limit entry.", exc_info=True)
            return False
        except Exception:
            logger.warning("Redis rate limiter unavailable; using in-process limiter.", exc_info=True)
    with _RATE_LIMIT_LOCK:
        hits = [ts for ts in _RATE_LIMIT_WINDOWS.get(key, []) if now - ts < window_sec]
        if len(hits) >= limit:
            _RATE_LIMIT_WINDOWS[key] = hits
            return False
        hits.append(now)
        _RATE_LIMIT_WINDOWS[key] = hits
        return True


def _get_redis_rate_limiter():
    """Lazily initialize a Redis client for distributed API rate limiting when REDIS_URL is set."""
    global _REDIS_RL_CLIENT, _REDIS_RL_INIT_ATTEMPTED
    redis_url = os.environ.get("REDIS_URL", "").strip()
    if not redis_url:
        return None
    if _REDIS_RL_CLIENT is not None:
        return _REDIS_RL_CLIENT
    if _REDIS_RL_INIT_ATTEMPTED:
        return None
    _REDIS_RL_INIT_ATTEMPTED = True
    try:
        import redis
        _REDIS_RL_CLIENT = redis.from_url(
            redis_url,
            decode_responses=True,
            socket_connect_timeout=1.0,
            socket_timeout=1.0,
        )
    except Exception as exc:
        logger.warning("Redis rate limiter unavailable (%s); falling back to in-memory window.", exc)
        _REDIS_RL_CLIENT = None
    return _REDIS_RL_CLIENT


def _check_api_key_rate_limit(key_id: str, max_per_min: int) -> None:
    now = time.time()
    r = _get_redis_rate_limiter()
    if r is not None:
        try:
            bucket = int(now // 60)
            rkey = f"ml:ratelimit:{key_id}:{bucket}"
            count = int(r.incr(rkey))
            if count == 1:
                r.expire(rkey, 65)
            if count > max_per_min:
                raise HTTPException(
                    status_code=429,
                    detail=f"API rate limit exceeded ({max_per_min} req/min). Please back off and retry.",
                )
            return
        except HTTPException:
            raise
        except Exception as exc:
            logger.warning("Redis rate limit check failed (%s); using in-memory fallback.", exc)

    cutoff = now - 60.0
    with _RATE_LIMIT_LOCK:
        history = _RATE_LIMIT_WINDOWS.setdefault(key_id, [])
        # Prune older than 60s
        history = [ts for ts in history if ts >= cutoff]
        if len(history) >= max_per_min:
            _RATE_LIMIT_WINDOWS[key_id] = history
            raise HTTPException(
                status_code=429,
                detail=f"API rate limit exceeded ({max_per_min} req/min). Please back off and retry.",
            )
        history.append(now)
        _RATE_LIMIT_WINDOWS[key_id] = history


@dataclass
class AuthContext:
    user: User
    tenant_id: str
    auth_type: str  # "session" | "api_key"
    api_key: Optional[APIKey] = None
    scopes: List[str] = field(default_factory=list)


def _extract_raw_api_key(request: Request) -> Optional[str]:
    raw_key = request.headers.get("x-api-key")
    if raw_key:
        return raw_key.strip()
    auth_header = request.headers.get("authorization", "").strip()
    if auth_header.startswith("Bearer "):
        token = auth_header[7:].strip()
        if token.startswith("ml_live_"):
            return token
    return None


def authenticate_request(
    request: Request,
    db: Session = Depends(get_db),
    required_scope: Optional[str] = None,
    allow_guest: bool = False,
) -> AuthContext:
    """
    Dual-mode authentication dependency:
    Accepts an active API Key (X-API-Key / Authorization: Bearer ml_live_...),
    a verified browser session, or 1-run guest access if allow_guest=True.
    """
    raw_key = _extract_raw_api_key(request)

    if raw_key:
        # Validate API Key
        key_hash = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
        api_key = get_api_key_by_hash(db, key_hash)
        if api_key is None or api_key.revoked_at is not None:
            raise HTTPException(status_code=401, detail="Invalid or revoked API key.")

        # Scope enforcement
        key_scopes = json.loads(api_key.scopes or "[]")
        if required_scope and (required_scope not in key_scopes and "*" not in key_scopes):
            raise HTTPException(
                status_code=403,
                detail=f"API key lacks required scope '{required_scope}'. Granted: {key_scopes}",
            )

        # Sliding window rate limit check
        _check_api_key_rate_limit(api_key.id, api_key.rate_limit_per_min)

        # Update last used timestamp
        api_key.last_used_at = utc_now()
        db.commit()

        # Resolve associated User or synthesize tenant service user
        tenant_id = api_key.tenant_id
        user = db.query(User).filter(User.org_id == tenant_id).first() or db.query(User).filter(User.id == tenant_id).first()
        if user is None:
            user = User(
                id=tenant_id,
                email=f"api_{tenant_id[:8]}@enterprise.internal",
                org_id=tenant_id,
                email_verified=True,
            )
        setattr(user, "tenant_id", tenant_id)

        auth_ctx = AuthContext(
            user=user,
            tenant_id=tenant_id,
            auth_type="api_key",
            api_key=api_key,
            scopes=key_scopes,
        )
        setattr(request.state, "auth_context", auth_ctx)
        return auth_ctx

    # Fallback to session cookie
    user_id = request.session.get("user_id")
    if user_id:
        user = db.get(User, user_id)
        if user is not None:
            if request.session.get("is_guest"):
                if not allow_guest or not str(user.id).startswith("guest_"):
                    raise HTTPException(
                        status_code=401,
                        detail="Sign in to continue or provide an X-API-Key.",
                    )
                guest_scopes = ["model:write", "model:read"]
                if required_scope and required_scope not in guest_scopes:
                    raise HTTPException(
                        status_code=403,
                        detail=f"Guest access does not permit '{required_scope}'. Sign in to continue.",
                    )
                tenant_id = user.id
                setattr(user, "tenant_id", tenant_id)
                setattr(user, "is_guest", True)
                auth_ctx = AuthContext(
                    user=user,
                    tenant_id=tenant_id,
                    auth_type="guest",
                    api_key=None,
                    scopes=guest_scopes,
                )
                setattr(request.state, "auth_context", auth_ctx)
                setattr(request.state, "is_guest", True)
                return auth_ctx

            if request.session.get("session_version") != user.session_version:
                request.session.clear()
                raise HTTPException(status_code=401, detail="Your session has expired. Sign in again.")
            if not user.email_verified:
                raise HTTPException(status_code=403, detail="Verify your email address before using valuations.")

            tenant_id = getattr(user, "org_id", None) or user.id
            setattr(user, "tenant_id", tenant_id)

            auth_ctx = AuthContext(
                user=user,
                tenant_id=tenant_id,
                auth_type="session",
                api_key=None,
                scopes=["*"],
            )
            setattr(request.state, "auth_context", auth_ctx)
            return auth_ctx

    # Unauthenticated path: check for 1-run frictionless guest allowance
    if allow_guest:
        guest_run_used = (
            request.cookies.get("marketlens_guest_run") == "1"
            or bool(request.session.get("guest_run_used"))
        )
        if guest_run_used and required_scope == "model:write":
            raise HTTPException(
                status_code=401,
                detail="Guest valuation limit reached (1 run). Sign up for a 14-day free trial or sign in to continue.",
            )
        if required_scope == "model:write" and is_production():
            visitor_ip = client_ip(request.headers, request.client.host if request.client else "unknown")
            if not _allow_guest_ip(visitor_ip):
                raise HTTPException(
                    status_code=429,
                    detail="Guest valuation rate limit reached for this network. Sign up for a free trial to continue.",
                )

        # Synthesize persistent guest user for trial run (never trust unsigned client guest_id cookies)
        guest_id = f"guest_{secrets.token_hex(10)}"
        guest_email = f"{guest_id}@guest.valucore.local"
        guest_user = User(
            id=guest_id,
            email=guest_email,
            org_id=guest_id,
            email_verified=True,
            terms_accepted_at=utc_now(),
            session_version=1,
        )
        try:
            db.add(guest_user)
            db.commit()
            db.refresh(guest_user)
        except Exception:
            try:
                db.rollback()
            except Exception:
                logger.exception("Database rollback failed while creating guest session.")
            alt_id = f"guest_{secrets.token_hex(12)}"
            guest_user = User(
                id=alt_id,
                email=f"{alt_id}@guest.valucore.local",
                org_id=alt_id,
                email_verified=True,
                terms_accepted_at=utc_now(),
                session_version=1,
            )
            try:
                db.add(guest_user)
                db.commit()
                db.refresh(guest_user)
                guest_id = alt_id
            except Exception as db_exc:
                try:
                    db.rollback()
                except Exception:
                    logger.exception("Database rollback failed while creating guest session.")
                raise HTTPException(status_code=503, detail="Guest session unavailable. Please sign in or try again.") from db_exc

        guest_user.tenant_id = guest_id
        guest_user.is_guest = True
        try:
            request.session["user_id"] = guest_id
            request.session["session_version"] = guest_user.session_version
            request.session["is_guest"] = True
            if not request.session.get("csrf_token"):
                request.session["csrf_token"] = secrets.token_urlsafe(32)
        except Exception:
            pass

        auth_ctx = AuthContext(
            user=guest_user,
            tenant_id=guest_id,
            auth_type="guest",
            api_key=None,
            scopes=["model:write", "model:read"],
        )
        setattr(request.state, "auth_context", auth_ctx)
        setattr(request.state, "is_guest", True)
        return auth_ctx

    raise HTTPException(status_code=401, detail="Sign in to continue or provide an X-API-Key.")


def require_scope(scope: str, allow_guest: bool = False) -> Callable:
    """Dependency factory that validates a required scope when using API keys."""
    def _scope_dependency(request: Request, db: Session = Depends(get_db)) -> AuthContext:
        return authenticate_request(request, db=db, required_scope=scope, allow_guest=allow_guest)
    return _scope_dependency


require_model_write = require_scope("model:write", allow_guest=True)
require_diagnostics_read = require_scope("diagnostics:read")
require_audit_read = require_scope("audit:read")


def optional_audit_auth(request: Request, db: Session = Depends(get_db)) -> Optional[AuthContext]:
    """Validates API key and 'audit:read' scope if API key header is supplied."""
    raw_key = _extract_raw_api_key(request)
    if raw_key:
        return authenticate_request(request, db=db, required_scope="audit:read")
    return None


def get_current_user(request: Request, db: Session = Depends(get_db)) -> User:
    auth_ctx = authenticate_request(request, db=db)
    return auth_ctx.user


def get_verified_user(request: Request, db: Session = Depends(get_db)) -> User:
    auth_ctx = authenticate_request(request, db=db)
    return auth_ctx.user


def get_session_user(request: Request, db: Session = Depends(get_db)) -> User:
    """A signed-in person, never an API key.

    Billing changes move money and change a paid plan: no API key scope grants
    that, so those routes refuse key authentication outright.
    """
    if _extract_raw_api_key(request):
        raise HTTPException(status_code=403, detail="Billing changes need a signed-in session, not an API key.")
    return authenticate_request(request, db=db).user
