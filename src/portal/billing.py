from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
from src.runtime_config import is_production
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .database import Subscription, User, WebhookEvent, get_db, utc_now
from .dependencies import get_session_user
from .plans import account_summary, effective_plan, plan_catalog
from .security import check_csrf

try:
    import stripe
    STRIPE_AVAILABLE = True
except ImportError:
    stripe = None  # type: ignore
    STRIPE_AVAILABLE = False

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/billing", tags=["billing"])
RAZORPAY_API = "https://api.razorpay.com/v1"


class CheckoutRequest(BaseModel):
    plan_key: str


class StripeCheckoutRequest(BaseModel):
    plan_key: str
    currency: str = "usd"
    success_url: str | None = None
    cancel_url: str | None = None


class CheckoutVerification(BaseModel):
    razorpay_subscription_id: str
    razorpay_payment_id: str
    razorpay_signature: str


def _is_production() -> bool:
    return is_production()


def _sandbox_allowed() -> bool:
    if not _is_production():
        return True
    return os.environ.get("ALLOW_BILLING_SANDBOX", "").strip().lower() in ("1", "true", "yes")


def _validate_redirect_url(url: str | None, base_url: str, default_url: str) -> str:
    if not url:
        return default_url
    cleaned = url.strip()
    if not (cleaned.startswith(base_url + "/") or cleaned == base_url):
        raise HTTPException(status_code=400, detail="Invalid redirect URL origin.")
    return cleaned


def _public_base_url(request: Request) -> str:
    configured = os.environ.get("PUBLIC_APP_URL")
    railway_domain = os.environ.get("RAILWAY_PUBLIC_DOMAIN")
    if configured:
        return configured.rstrip("/")
    if railway_domain:
        return f"https://{railway_domain}".rstrip("/")
    return str(request.base_url).rstrip("/")


def _stripe_price_id(plan_key: str, currency: str = "usd") -> str:
    cur = currency.upper()
    pk = plan_key.upper()
    price_id = (
        os.environ.get(f"STRIPE_PRICE_ID_{pk}_{cur}")
        or os.environ.get(f"STRIPE_PRICE_ID_{pk}")
    )
    if not price_id:
        if not _sandbox_allowed():
            raise HTTPException(
                status_code=503,
                detail=f"Stripe price ID is not configured for {plan_key}/{cur}.",
            )
        return f"price_test_{plan_key}_{currency.lower()}"
    return price_id


_PAID_PLANS = ("pro", "business", "enterprise")


def _plan_for_stripe_price(price_id: str | None) -> str | None:
    """Map a Stripe price id back to the app's plan key, or None if unknown."""
    if not price_id:
        return None
    for plan in _PAID_PLANS:
        prefix = f"STRIPE_PRICE_ID_{plan.upper()}"
        for name, value in os.environ.items():
            if value == price_id and (name == prefix or name.startswith(prefix + "_")):
                return plan
        if _sandbox_allowed() and price_id.startswith(f"price_test_{plan}_"):
            return plan
    return None


def _stripe_item_price_id(stripe_sub: Any) -> str | None:
    items = ((stripe_sub or {}).get("items") or {}).get("data") or []
    if not items:
        return None
    price = items[0].get("price") or {}
    return price.get("id") if isinstance(price, dict) else str(price)


def _claim_webhook_event(db: Session, provider: str, raw_event_id: str) -> bool:
    """Atomically claim a webhook event ID to prevent concurrent replay races."""
    digest = raw_event_id if len(raw_event_id) <= 96 else hashlib.sha256(raw_event_id.encode("utf-8")).hexdigest()
    scoped_id = f"{provider}:{digest}"
    try:
        with db.begin_nested():
            db.add(WebhookEvent(event_id=scoped_id))
            db.flush()
        return True
    except IntegrityError:
        return False


def _credentials() -> tuple[str, str]:
    key_id = os.environ.get("RAZORPAY_KEY_ID")
    key_secret = os.environ.get("RAZORPAY_KEY_SECRET")
    if not key_id or not key_secret:
        raise HTTPException(status_code=503, detail="Razorpay checkout is not configured yet.")
    return key_id, key_secret


def _subscription_expiry(entity: dict[str, Any]) -> datetime | None:
    value = entity.get("current_end") or entity.get("end_at")
    if not value:
        return None
    return datetime.fromtimestamp(int(value), tz=timezone.utc)


async def _razorpay_request(
    method: str,
    path: str,
    *,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    key_id, key_secret = _credentials()
    try:
        async with httpx.AsyncClient(timeout=20, auth=(key_id, key_secret)) as client:
            response = await client.request(
                method,
                f"{RAZORPAY_API}{path}",
                json=payload,
            )
            response.raise_for_status()
            return response.json()
    except httpx.HTTPStatusError as exc:
        logger.warning("Razorpay API returned HTTP %s for %s.", exc.response.status_code, path)
        raise HTTPException(status_code=502, detail="The payment provider could not process this request.")
    except httpx.HTTPError:
        logger.exception("Could not reach Razorpay.")
        raise HTTPException(status_code=502, detail="The payment provider is temporarily unavailable.")


@router.get("/geo-currency")
def detect_geo_currency(request: Request) -> dict[str, str]:
    """
    Detects the visitor's local currency based on IP geographic headers from edge proxies (Railway/Cloudflare).
    """
    country = (
        request.headers.get("cf-ipcountry")
        or request.headers.get("x-forwarded-country")
        or request.headers.get("x-country-code")
        or ""
    ).upper().strip()

    if country == "IN":
        return {"currency": "INR", "symbol": "₹", "country": "IN", "region": "India"}
    if country in {"GB", "UK"}:
        return {"currency": "GBP", "symbol": "£", "country": "GB", "region": "United Kingdom"}

    euro_countries = {
        "AT", "BE", "CY", "EE", "FI", "FR", "DE", "GR", "IE", "IT", "LV", "LT",
        "LU", "MT", "NL", "PT", "SK", "SI", "ES", "CH", "NO", "SE", "DK", "PL", "CZ"
    }
    if country in euro_countries:
        return {"currency": "EUR", "symbol": "€", "country": country, "region": "Europe"}

    return {"currency": "USD", "symbol": "$", "country": country or "US", "region": "Global"}


@router.get("/plans")
def public_plans() -> dict[str, object]:
    catalog = plan_catalog()
    plans: list[dict[str, object]] = []
    for key, plan in catalog.items():
        if key in {"free", "free_trial"}:
            continue
        plans.append(
            {
                "key": key,
                "name": plan["name"],
                "price_paise": plan["price_paise"],
                "currency": "INR",
                "prices": plan.get("prices", {"USD": 0, "INR": 0, "EUR": 0, "GBP": 0}),
                "trial_days": 0,
                "features": plan.get("features", []),
                "monthly_valuations": plan["monthly_valuations"],
                "checkout_available": True,
            }
        )
    return {"plans": plans}


@router.post("/checkout")
async def create_checkout(
    payload: CheckoutRequest,
    request: Request,
    user: User = Depends(get_session_user),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    check_csrf(request)
    if payload.plan_key not in {"pro", "business", "enterprise"}:
        raise HTTPException(status_code=422, detail="Choose a paid plan to start checkout.")

    current_subscription = db.get(Subscription, user.id)
    current_plan, _ = effective_plan(db, user.id)
    if current_plan not in {"free", "free_trial"}:
        raise HTTPException(status_code=409, detail="Cancel or change your existing subscription before checking out.")

    catalog = plan_catalog()
    plan = catalog[payload.plan_key]

    has_razorpay_keys = bool(os.environ.get("RAZORPAY_KEY_ID") and os.environ.get("RAZORPAY_KEY_SECRET"))
    plan_env = str(plan.get("razorpay_plan_env") or "")
    provider_plan_id = os.environ.get(plan_env)

    # Fail-safe zero-credential sandbox upgrade when live merchant keys are not yet bound (blocked in production unless explicitly allowed)
    if not has_razorpay_keys or not provider_plan_id:
        if not _sandbox_allowed():
            raise HTTPException(status_code=503, detail="Razorpay checkout is not configured for production.")
        sub_id = f"sub_demo_{uuid4().hex[:12]}"
        subscription = current_subscription or Subscription(user_id=user.id, tenant_id=user.tenant_id)
        subscription.provider = "razorpay_demo"
        subscription.provider_subscription_id = sub_id
        subscription.provider_plan_id = f"plan_{payload.plan_key}"
        subscription.plan_key = payload.plan_key
        subscription.status = "active"
        subscription.current_period_end = utc_now() + timedelta(days=30)
        subscription.cancel_at_period_end = False
        subscription.updated_at = utc_now()
        db.add(subscription)
        db.commit()
        return {
            "mode": "demo_active",
            "status": "active",
            "plan_key": payload.plan_key,
            "account": account_summary(db, user),
            "message": f"Successfully activated {plan['name']} tier! {plan['monthly_valuations']} valuation credits and API keys unlocked.",
        }

    if current_subscription and current_subscription.provider_subscription_id:
        if current_subscription.status in {"created", "pending", "authenticated"}:
            if (
                current_subscription.plan_key != payload.plan_key
                or current_subscription.provider_plan_id != provider_plan_id
            ):
                raise HTTPException(status_code=409, detail="Finish or cancel your existing checkout first.")
            key_id, _ = _credentials()
            return {
                "key_id": key_id,
                "subscription_id": current_subscription.provider_subscription_id,
                "name": "ValuCore",
                "description": f"{plan['name']} monthly subscription",
                "plan_key": payload.plan_key,
                "amount_paise": plan["price_paise"],
                "email": user.email,
            }

    provider_plan = await _razorpay_request("GET", f"/plans/{provider_plan_id}")
    item = provider_plan.get("item") or {}
    if (
        item.get("amount") != plan["price_paise"]
        or item.get("currency") != "INR"
        or provider_plan.get("period") != "monthly"
        or provider_plan.get("interval") != 1
    ):
        logger.error("Configured Razorpay plan %s does not match the application catalog.", payload.plan_key)
        raise HTTPException(
            status_code=503,
            detail=f"The configured {plan['name']} Razorpay plan must be monthly and match the displayed INR price.",
        )

    provider_subscription = await _razorpay_request(
        "POST",
        "/subscriptions",
        payload={
            "plan_id": provider_plan_id,
            "total_count": 120,
            "quantity": 1,
            "customer_notify": 1,
            "notes": {"user_id": user.id, "plan_key": payload.plan_key},
        },
    )
    provider_id = provider_subscription.get("id")
    if not provider_id:
        logger.error("Razorpay subscription creation returned no subscription identifier.")
        raise HTTPException(status_code=502, detail="The payment provider returned an incomplete checkout response.")

    subscription = current_subscription or Subscription(user_id=user.id, tenant_id=user.tenant_id)
    subscription.provider = "razorpay"
    subscription.provider_subscription_id = str(provider_id)
    subscription.provider_plan_id = provider_plan_id
    subscription.plan_key = payload.plan_key
    subscription.status = str(provider_subscription.get("status", "created"))
    subscription.current_period_end = _subscription_expiry(provider_subscription)
    subscription.cancel_at_period_end = False
    db.add(subscription)
    db.commit()
    return {
        "key_id": os.environ["RAZORPAY_KEY_ID"],
        "subscription_id": provider_id,
        "name": "ValuCore",
        "description": f"{plan['name']} monthly subscription",
        "plan_key": payload.plan_key,
        "amount_paise": plan["price_paise"],
        "email": user.email,
    }


@router.post("/verify")
async def verify_checkout(
    payload: CheckoutVerification,
    request: Request,
    user: User = Depends(get_session_user),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    check_csrf(request)
    _, key_secret = _credentials()
    subscription = db.get(Subscription, user.id)
    if not subscription or subscription.provider_subscription_id != payload.razorpay_subscription_id:
        raise HTTPException(status_code=400, detail="This payment does not match your account.")
    expected_signature = hmac.new(
        key_secret.encode("utf-8"),
        f"{payload.razorpay_payment_id}|{payload.razorpay_subscription_id}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(expected_signature, payload.razorpay_signature):
        raise HTTPException(status_code=400, detail="Payment verification failed.")

    provider_subscription = await _razorpay_request(
        "GET",
        f"/subscriptions/{payload.razorpay_subscription_id}",
    )
    notes = provider_subscription.get("notes") or {}
    if notes.get("user_id") != user.id or notes.get("plan_key") != subscription.plan_key:
        raise HTTPException(status_code=400, detail="This payment does not match your account or selected plan.")
    subscription.status = str(provider_subscription.get("status", "pending"))
    subscription.current_period_end = _subscription_expiry(provider_subscription)
    subscription.updated_at = utc_now()
    db.commit()
    return {
        "status": subscription.status,
        "account": account_summary(db, user),
        "message": (
            "Subscription activated."
            if subscription.status in {"active", "trialing"}
            else "Payment received. Subscription activation is being confirmed."
        ),
    }


class UpgradePlanRequest(BaseModel):
    plan_key: str


@router.post("/upgrade")
async def upgrade_subscription_plan(
    payload: UpgradePlanRequest,
    request: Request,
    user: User = Depends(get_session_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """
    Self-serve plan upgrade/change for active subscribers.
    Supports live Stripe proration, sandbox/trial upgrades, or signals checkout when unsubscribed.
    """
    check_csrf(request)
    if payload.plan_key not in {"pro", "business", "enterprise"}:
        raise HTTPException(status_code=422, detail="Choose a valid paid plan (pro, business, or enterprise).")

    subscription = db.get(Subscription, user.id)
    current_plan, _ = effective_plan(db, user.id)
    if (
        subscription is None
        or current_plan in {"free", "free_trial"}
        or not subscription.provider_subscription_id
        or subscription.status not in {"active", "trialing", "authenticated"}
    ):
        return {
            "requires_checkout": True,
            "plan_key": payload.plan_key,
            "message": "Complete checkout to activate this plan.",
        }

    stripe_key = os.environ.get("STRIPE_SECRET_KEY")
    stripe_live = subscription.provider == "stripe" and bool(stripe_key) and stripe is not None
    stripe_cancel: Any = None
    snapshot_sub_id = subscription.provider_subscription_id

    # For live Stripe, Stripe's price is the source of truth: only short-circuit
    # when Stripe already bills the requested tier, so a retry can repair drift.
    if subscription.plan_key == payload.plan_key and not stripe_live:
        return {
            "status": "unchanged",
            "plan_key": payload.plan_key,
            "account": account_summary(db, user),
            "message": f"You are already on the {payload.plan_key.title()} plan.",
        }

    if subscription.provider == "stripe":
        if stripe_live:
            try:
                stripe.api_key = stripe_key
                stripe_sub = stripe.Subscription.retrieve(subscription.provider_subscription_id)
                items = (stripe_sub.get("items") or {}).get("data") or []
                if not items:
                    raise ValueError("No subscription item found on Stripe subscription.")
                stripe_plan = _plan_for_stripe_price(_stripe_item_price_id(stripe_sub))
                if stripe_plan == payload.plan_key:
                    if subscription.plan_key == payload.plan_key:
                        # A retry on the billed tier still repairs a drifted cancel flag.
                        _reload_if_current(db, subscription, snapshot_sub_id)
                        subscription.cancel_at_period_end = bool(stripe_sub.get("cancel_at_period_end"))
                        subscription.updated_at = utc_now()
                        db.commit()
                        return {
                            "status": "unchanged",
                            "plan_key": payload.plan_key,
                            "account": account_summary(db, user),
                            "message": f"You are already on the {payload.plan_key.title()} plan.",
                        }
                else:
                    # Stay in the currency the subscriber already pays in; Stripe
                    # cannot switch a subscription item's currency in place.
                    current_price = items[0].get("price") or {}
                    sub_currency = str(current_price.get("currency") or "usd").lower()
                    new_price_id = _stripe_price_id(payload.plan_key, sub_currency)
                    updated = stripe.Subscription.modify(
                        subscription.provider_subscription_id,
                        items=[{"id": items[0]["id"], "price": new_price_id}],
                        proration_behavior="create_prorations",
                    )
                    if isinstance(updated, dict) or hasattr(updated, "get"):
                        stripe_sub = updated
                # A price change does not touch a scheduled cancellation in
                # Stripe, so mirror Stripe's flag rather than clearing it.
                stripe_cancel = stripe_sub.get("cancel_at_period_end")
            except HTTPException:
                raise
            except Exception as exc:
                logger.warning("Stripe subscription upgrade failed: %s", exc)
                if not _sandbox_allowed():
                    raise HTTPException(status_code=502, detail="Could not update subscription with Stripe.")
        elif not _sandbox_allowed():
            raise HTTPException(status_code=503, detail="Stripe billing is not configured for production.")
    elif subscription.provider == "razorpay":
        if not _sandbox_allowed():
            return {
                "requires_checkout": True,
                "plan_key": payload.plan_key,
                "message": "Cancel your existing Razorpay cycle or contact billing to switch tiers.",
            }
    elif subscription.provider not in {"sandbox", "razorpay_demo", "trial", "saml_sso"}:
        raise HTTPException(status_code=409, detail="Current subscription provider does not support self-serve upgrades.")

    if stripe_live:
        _reload_if_current(db, subscription, snapshot_sub_id)
    subscription.plan_key = payload.plan_key
    if stripe_live:
        if stripe_cancel is not None:
            subscription.cancel_at_period_end = bool(stripe_cancel)
    else:
        subscription.cancel_at_period_end = False
    subscription.updated_at = utc_now()
    db.commit()
    return {
        "status": "upgraded",
        "plan_key": payload.plan_key,
        "account": account_summary(db, user),
        "message": f"Successfully upgraded to {payload.plan_key.title()}!",
    }


def _reload_if_current(db: Session, subscription: Subscription, snapshot_sub_id: str | None) -> None:
    """Re-read the row under a lock; refuse the write if a webhook or checkout changed it meanwhile."""
    db.refresh(subscription, with_for_update=True)
    if (
        subscription.provider_subscription_id != snapshot_sub_id
        or subscription.status not in {"active", "trialing", "authenticated"}
    ):
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Your subscription changed while this request ran. Reload billing and try again.",
        )


@router.post("/cancel")
async def cancel_subscription(
    request: Request,
    user: User = Depends(get_session_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    check_csrf(request)
    subscription = db.get(Subscription, user.id)
    if (
        subscription is None
        or not subscription.provider_subscription_id
        or subscription.status not in {"active", "trialing", "authenticated"}
    ):
        raise HTTPException(status_code=409, detail="There is no active subscription to cancel.")

    if subscription.provider == "razorpay":
        await _razorpay_request(
            "POST",
            f"/subscriptions/{subscription.provider_subscription_id}/cancel",
            payload={"cancel_at_cycle_end": 1},
        )
    elif subscription.provider == "stripe":
        stripe_key = os.environ.get("STRIPE_SECRET_KEY")
        if stripe_key and stripe is not None:
            try:
                stripe.api_key = stripe_key
                stripe.Subscription.modify(
                    subscription.provider_subscription_id,
                    cancel_at_period_end=True,
                )
            except Exception as exc:
                logger.warning("Stripe subscription cancellation failed: %s", exc)
                if not _sandbox_allowed():
                    raise HTTPException(status_code=502, detail="Could not cancel subscription with Stripe.")
        elif not _sandbox_allowed():
            raise HTTPException(status_code=503, detail="Stripe billing is not configured for production.")
    elif subscription.provider not in {"razorpay_demo", "sandbox", "trial", "saml_sso"}:
        raise HTTPException(status_code=409, detail="There is no active subscription to cancel.")

    subscription.cancel_at_period_end = True
    subscription.updated_at = utc_now()
    db.commit()
    return {"status": "cancellation_scheduled", "message": "Your subscription will remain active until the billing period ends."}


@router.post("/webhook")
async def razorpay_webhook(
    request: Request,
    signature: str | None = Header(default=None, alias="X-Razorpay-Signature"),
    event_id: str | None = Header(default=None, alias="X-Razorpay-Event-Id"),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    webhook_secret = os.environ.get("RAZORPAY_WEBHOOK_SECRET")
    if not webhook_secret:
        raise HTTPException(status_code=503, detail="Razorpay webhooks are not configured.")
    if not signature:
        raise HTTPException(status_code=400, detail="Missing X-Razorpay-Signature header.")
    body = await request.body()
    expected = hmac.new(webhook_secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature.strip().lower()):
        raise HTTPException(status_code=400, detail="Webhook signature verification failed.")
    try:
        payload = json.loads(body.decode("utf-8"))
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON webhook payload.")
    event_name = str(payload.get("event", ""))
    resolved_event_id = event_id or hashlib.sha256(body).hexdigest()
    if not _claim_webhook_event(db, "razorpay", resolved_event_id):
        return {"status": "already_processed"}

    entity = (
        (payload.get("payload") or {})
        .get("subscription", {})
        .get("entity", {})
    )
    provider_id = entity.get("id")
    subscription = db.scalar(
        select(Subscription).where(Subscription.provider_subscription_id == provider_id)
    ) if provider_id else None
    if subscription:
        status_by_event = {
            "subscription.activated": "active",
            "subscription.charged": "active",
            "subscription.resumed": "active",
            "subscription.pending": "past_due",
            "subscription.paused": "paused",
            "subscription.halted": "halted",
            "subscription.cancelled": "cancelled",
            "subscription.completed": "completed",
        }
        if event_name in status_by_event:
            subscription.status = status_by_event[event_name]
        elif entity.get("status"):
            subscription.status = str(entity["status"])
        if event_name in {"subscription.cancelled", "subscription.completed"}:
            subscription.cancel_at_period_end = False
        new_expiry = _subscription_expiry(entity)
        if new_expiry is not None:
            subscription.current_period_end = new_expiry
        subscription.updated_at = utc_now()
    db.commit()
    return {"status": "accepted"}


@router.post("/stripe/checkout")
async def create_stripe_checkout(
    payload: StripeCheckoutRequest,
    request: Request,
    user: User = Depends(get_session_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    check_csrf(request)
    if payload.plan_key not in {"pro", "business", "enterprise"}:
        raise HTTPException(status_code=422, detail="Choose a paid plan (pro, business, or enterprise) to start checkout.")

    currency = payload.currency.lower()
    if currency not in {"usd", "eur", "gbp", "inr"}:
        raise HTTPException(status_code=422, detail="Supported currencies are USD, EUR, GBP, and INR.")

    current_plan, _ = effective_plan(db, user.id)
    if current_plan not in {"free", "free_trial"}:
        raise HTTPException(status_code=409, detail="Cancel or change your existing subscription before checking out.")

    base_url = _public_base_url(request)
    success_url = _validate_redirect_url(
        payload.success_url,
        base_url,
        f"{base_url}/app?checkout=success&session_id={{CHECKOUT_SESSION_ID}}",
    )
    cancel_url = _validate_redirect_url(
        payload.cancel_url,
        base_url,
        f"{base_url}/app?checkout=cancel",
    )

    stripe_key = os.environ.get("STRIPE_SECRET_KEY")
    price_id = _stripe_price_id(payload.plan_key, currency)

    if stripe_key and stripe is not None:
        try:
            stripe.api_key = stripe_key
            session = stripe.checkout.Session.create(
                payment_method_types=["card"],
                line_items=[{"price": price_id, "quantity": 1}],
                mode="subscription",
                customer_email=user.email,
                client_reference_id=user.id,
                subscription_data={
                    "trial_period_days": 14,
                    "metadata": {
                        "user_id": user.id,
                        "tenant_id": getattr(user, "tenant_id", user.id),
                        "plan_key": payload.plan_key,
                    },
                },
                metadata={
                    "user_id": user.id,
                    "tenant_id": getattr(user, "tenant_id", user.id),
                    "plan_key": payload.plan_key,
                },
                success_url=success_url,
                cancel_url=cancel_url,
            )
            return {
                "checkout_url": session.url,
                "session_id": session.id,
                "provider": "stripe",
                "plan_key": payload.plan_key,
            }
        except Exception as exc:
            logger.warning("Stripe checkout session creation encountered: %s", exc)
            if not _sandbox_allowed():
                raise HTTPException(status_code=502, detail="Stripe checkout is temporarily unavailable.")
            mock_id = f"cs_test_{uuid4().hex[:16]}"
            mock_url = f"{base_url}/app?mock_stripe_checkout=1&session_id={mock_id}&plan={payload.plan_key}&currency={currency}"
            return {
                "checkout_url": mock_url,
                "session_id": mock_id,
                "provider": "stripe",
                "plan_key": payload.plan_key,
                "mode": "test_fallback",
            }

    # Zero-credential mock session for local tests and offline dev
    if not _sandbox_allowed():
        raise HTTPException(status_code=503, detail="Stripe checkout is not configured for production.")
    mock_id = f"cs_test_{uuid4().hex[:16]}"
    mock_url = f"{base_url}/app?mock_stripe_checkout=1&session_id={mock_id}&plan={payload.plan_key}&currency={currency}"
    return {
        "checkout_url": mock_url,
        "session_id": mock_id,
        "provider": "stripe",
        "plan_key": payload.plan_key,
        "mode": "mock",
    }


@router.post("/stripe/portal")
async def create_stripe_portal(
    request: Request,
    user: User = Depends(get_session_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    check_csrf(request)
    base_url = _public_base_url(request)
    stripe_key = os.environ.get("STRIPE_SECRET_KEY")
    sub = db.get(Subscription, user.id)

    if stripe_key and stripe is not None and sub and sub.provider_subscription_id:
        try:
            stripe.api_key = stripe_key
            stripe_sub = stripe.Subscription.retrieve(sub.provider_subscription_id)
            customer_id = getattr(stripe_sub, "customer", None)
            if customer_id:
                portal_session = stripe.billing_portal.Session.create(
                    customer=str(customer_id),
                    return_url=base_url,
                )
                return {"portal_url": portal_session.url}
        except Exception as exc:
            logger.warning("Stripe billing portal session creation: %s", exc)
            if not _sandbox_allowed():
                raise HTTPException(status_code=502, detail="Stripe billing portal is temporarily unavailable.")

    if not _sandbox_allowed():
        raise HTTPException(status_code=503, detail="Stripe billing portal is not configured for this subscription.")
    mock_url = f"{base_url}/app?portal=stripe_billing_mock"
    return {"portal_url": mock_url}


@router.post("/stripe/webhook")
async def stripe_webhook(
    request: Request,
    signature: str | None = Header(default=None, alias="Stripe-Signature"),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    body = await request.body()
    webhook_secret = os.environ.get("STRIPE_WEBHOOK_SECRET")

    event: dict[str, Any] = {}
    if webhook_secret and stripe is not None:
        if not signature:
            raise HTTPException(status_code=400, detail="Missing Stripe-Signature header.")
        try:
            event = stripe.Webhook.construct_event(body, signature, webhook_secret)
        except Exception:
            raise HTTPException(status_code=400, detail="Webhook signature verification failed.")
    else:
        if _is_production():
            raise HTTPException(status_code=503, detail="Stripe webhooks are not configured for production.")
        try:
            event = json.loads(body.decode("utf-8"))
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid JSON webhook payload.")

    event_id = str(event.get("id") or hashlib.sha256(body).hexdigest())
    if not _claim_webhook_event(db, "stripe", event_id):
        return {"status": "already_processed"}

    event_type = str(event.get("type", ""))
    data_obj = (event.get("data") or {}).get("object", {})

    if event_type == "checkout.session.completed":
        payment_status = data_obj.get("payment_status")
        if payment_status == "unpaid":
            db.commit()
            return {"status": "accepted"}
        user_id = data_obj.get("client_reference_id") or (data_obj.get("metadata") or {}).get("user_id")
        raw_plan = (data_obj.get("metadata") or {}).get("plan_key", "pro")
        plan_key = raw_plan if raw_plan in {"pro", "business", "enterprise"} else "pro"
        sub_id = data_obj.get("subscription")
        if user_id:
            user = db.get(User, user_id)
            if user is not None:
                sub = db.get(Subscription, user_id)
                if not sub:
                    tenant_id = getattr(user, "tenant_id", None) or getattr(user, "org_id", None) or user_id
                    sub = Subscription(user_id=user_id, tenant_id=tenant_id)
                    db.add(sub)
                sub.provider = "stripe"
                sub.provider_subscription_id = str(sub_id) if sub_id else f"sub_{uuid4().hex[:12]}"
                sub.plan_key = plan_key
                sub.status = "active"
                sub.current_period_end = utc_now() + timedelta(days=30)
                sub.cancel_at_period_end = False
                sub.updated_at = utc_now()

    elif event_type in ("customer.subscription.updated", "customer.subscription.created"):
        sub_id = data_obj.get("id")
        if sub_id:
            sub = db.scalar(select(Subscription).where(Subscription.provider_subscription_id == str(sub_id)))
            if sub:
                status = data_obj.get("status", sub.status)
                sub.status = "active" if status in ("active", "trialing") else status
                stripe_plan = _plan_for_stripe_price(_stripe_item_price_id(data_obj))
                if stripe_plan:
                    sub.plan_key = stripe_plan
                if data_obj.get("cancel_at_period_end") is not None:
                    sub.cancel_at_period_end = bool(data_obj.get("cancel_at_period_end"))
                if data_obj.get("current_period_end"):
                    sub.current_period_end = datetime.fromtimestamp(int(data_obj["current_period_end"]), tz=timezone.utc)
                sub.updated_at = utc_now()

    elif event_type == "customer.subscription.deleted":
        sub_id = data_obj.get("id")
        if sub_id:
            sub = db.scalar(select(Subscription).where(Subscription.provider_subscription_id == str(sub_id)))
            if sub:
                sub.status = "cancelled"
                sub.cancel_at_period_end = False
                sub.updated_at = utc_now()

    elif event_type == "invoice.payment_succeeded":
        sub_id = data_obj.get("subscription")
        if sub_id:
            sub = db.scalar(select(Subscription).where(Subscription.provider_subscription_id == str(sub_id)))
            if sub:
                sub.status = "active"
                line_items = (data_obj.get("lines") or {}).get("data") or []
                period_end_ts = (
                    (line_items[0].get("period") or {}).get("end")
                    if line_items and isinstance(line_items[0], dict)
                    else None
                ) or data_obj.get("period_end")
                if period_end_ts:
                    sub.current_period_end = datetime.fromtimestamp(int(period_end_ts), tz=timezone.utc)
                else:
                    sub.current_period_end = utc_now() + timedelta(days=30)
                sub.updated_at = utc_now()

    elif event_type == "invoice.payment_failed":
        sub_id = data_obj.get("subscription")
        if sub_id:
            sub = db.scalar(select(Subscription).where(Subscription.provider_subscription_id == str(sub_id)))
            if sub:
                sub.status = "past_due"
                sub.updated_at = utc_now()

    db.commit()
    return {"status": "accepted"}


class SandboxActivateRequest(BaseModel):
    plan_key: str = "pro"


@router.post("/sandbox/activate")
def activate_sandbox_subscription(
    payload: SandboxActivateRequest,
    request: Request,
    user: User = Depends(get_session_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """
    1-Click Instant Upgrade Sandbox for zero-friction evaluation.
    Provisions pro or business tier with immediate credit unlock.
    """
    check_csrf(request)
    if not _sandbox_allowed():
        raise HTTPException(status_code=403, detail="Sandbox activation is disabled in production.")
    plan_key = payload.plan_key if payload.plan_key in ("pro", "business") else "pro"
    catalog = plan_catalog()
    plan_info = catalog.get(plan_key, catalog["pro"])

    sub = db.get(Subscription, user.id)
    if not sub:
        sub = Subscription(user_id=user.id, tenant_id=user.tenant_id)
        db.add(sub)
    sub.provider = "sandbox"
    sub.provider_subscription_id = f"sub_sbx_{uuid4().hex[:12]}"
    sub.plan_key = plan_key
    sub.status = "active"
    sub.current_period_end = utc_now() + timedelta(days=30)
    sub.cancel_at_period_end = False
    sub.updated_at = utc_now()
    db.commit()

    return {
        "status": "active",
        "plan_key": plan_key,
        "account": account_summary(db, user),
        "message": f"Successfully activated {plan_info['name']}! All features, ERP connectors, and API key vault unlocked.",
    }


class EnterpriseQuoteRequest(BaseModel):
    company_name: str = Field(min_length=1, max_length=200)
    contact_email: str = Field(min_length=3, max_length=320)
    seats: int = Field(default=10, ge=1, le=10000)
    erp_system: str = Field(default="Tally / NetSuite / SAP", max_length=120)
    custom_invariants: bool = True
    dedicated_vpc: bool = False


@router.post("/enterprise/quote")
def create_enterprise_quote(
    payload: EnterpriseQuoteRequest,
    request: Request,
    user: User = Depends(get_session_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    check_csrf(request)
    """
    Enterprise Sovereign Concierge Quote Generator (₹4,00,000 / $5,000 Annual Contract).
    Issues instant formal pro-forma quote with Net-30 invoice terms.
    """
    quote_id = f"ML-ENT-{datetime.now().strftime('%Y%m')}-{uuid4().hex[:6].upper()}"
    annual_price_inr = 400000
    annual_price_usd = 5000
    return {
        "quote_id": quote_id,
        "company_name": payload.company_name,
        "contact_email": payload.contact_email,
        "seats": payload.seats,
        "erp_system": payload.erp_system,
        "annual_price_inr": annual_price_inr,
        "annual_price_usd": annual_price_usd,
        "payment_terms": "Net-30 Corporate Invoicing (NEFT / RTGS / SWIFT)",
        "features": [
            f"{payload.seats} Enterprise Team Member Seats with SAML SSO",
            "Unlimited Institutional Valuations & DCF Models (0.00 Plug Error)",
            f"Dedicated Read-Only ERP Sync Connector ({payload.erp_system})",
            "Cryptographic SHA-256 Merkle Provenance Ledger with Big-4 Audit Attestation",
            "24/7 Dedicated Forward Deployed Financial Architect SLA (99.9% Uptime)",
            "Custom Branded Board Pack Templates (.xlsx, .pdf, .pptx)",
        ],
        "created_at": utc_now().isoformat(),
        "status": "issued",
        "message": f"Enterprise Sovereign quote {quote_id} generated successfully.",
    }
