"""Central runtime configuration: environment detection and secret loading.

Production must never fall back to placeholder or hard-coded secrets. Outside
production, development placeholders are allowed so local runs and tests work
without real credentials.
"""
from __future__ import annotations

import os

PRODUCTION_ENV_NAMES = frozenset({"production", "prod"})
# Env vars that free/managed hosts set automatically. Any of them means we are
# deployed, so production safeguards switch on even if APP_ENV was forgotten.
PLATFORM_MARKERS = ("RAILWAY_ENVIRONMENT", "RENDER", "KOYEB_APP_NAME", "FLY_APP_NAME", "SPACE_ID")
# Platforms whose router appends the visitor's address as the last X-Forwarded-For hop.
APPENDING_ROUTER_MARKERS = ("RENDER", "RAILWAY_ENVIRONMENT", "KOYEB_APP_NAME", "SPACE_ID")


class MissingSecretError(RuntimeError):
    """Raised when a required secret is absent in production."""


def is_production() -> bool:
    app_env = os.environ.get("APP_ENV", "").strip().lower()
    if app_env in PRODUCTION_ENV_NAMES:
        return True
    return any(os.environ.get(name, "").strip() for name in PLATFORM_MARKERS)


DEFAULT_PUBLIC_URL = "https://valucore.onrender.com"


def public_app_url() -> str:
    """The one public address of the app. Changing domain = changing PUBLIC_APP_URL."""
    return (os.environ.get("PUBLIC_APP_URL", "").strip() or DEFAULT_PUBLIC_URL).rstrip("/")


def host_names(written: str) -> list[str]:
    """Host names from a comma-separated setting, also when written as full addresses."""
    bare = (item.strip().lower().split("://", 1)[-1].split("/")[0].split(":")[0] for item in written.split(","))
    return [host for host in bare if host]


def client_ip(headers, fallback: str) -> str:
    """Visitor IP for rate limiting, from an address the visitor cannot choose.

    - CF-Connecting-IP, only when TRUST_CLOUDFLARE=1 (the app sits behind Cloudflare).
    - Behind a hosting platform's router, the last X-Forwarded-For entry: the one that
      router appended. Earlier entries are whatever the client sent.
    - Otherwise the socket peer (`fallback`): with no proxy in front, the header is the
      caller's own text.
    """
    if os.environ.get("TRUST_CLOUDFLARE", "").strip() == "1":
        cf_ip = (headers.get("cf-connecting-ip") or "").strip()
        if cf_ip:
            return cf_ip
    if os.environ.get("FLY_APP_NAME", "").strip():
        # Fly's last hop is its own app address; it names the visitor in Fly-Client-IP.
        return (headers.get("fly-client-ip") or "").strip() or fallback
    if not any(os.environ.get(name, "").strip() for name in APPENDING_ROUTER_MARKERS):
        return fallback
    hops = [hop.strip() for hop in (headers.get("x-forwarded-for") or "").split(",") if hop.strip()]
    return hops[-1] if hops else fallback


def on_managed_platform() -> bool:
    """True when a hosting platform's edge router fronts the app."""
    return any(os.environ.get(name, "").strip() for name in PLATFORM_MARKERS)


def credential(name: str, dev_placeholder: str) -> str:
    """Return env var `name`; use `dev_placeholder` only outside production."""
    value = os.environ.get(name, "").strip()
    if value:
        return value
    if is_production():
        raise MissingSecretError(f"{name} is not configured; this integration is unavailable in production.")
    return dev_placeholder
