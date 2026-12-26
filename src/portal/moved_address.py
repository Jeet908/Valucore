"""Forwards pages asked for at an address the app has moved away from.

Off until OLD_APP_HOSTS names an old address. Links in reports and emails already
sent then open the same page at PUBLIC_APP_URL. Programs are left alone: API calls,
sign-in returns and payment notifications keep working at the old address.
"""
from __future__ import annotations

import os
from urllib.parse import quote, urlsplit

from starlette.requests import Request

from src.runtime_config import host_names, public_app_url

FORWARDED_METHODS = frozenset({"GET", "HEAD"})
LEFT_AT_THE_OLD_ADDRESS = ("/api/", "/static/")


def new_address_for(request: Request) -> str | None:
    """Where this page lives now, or None if the request should be answered here."""
    old_hosts = host_names(os.environ.get("OLD_APP_HOSTS", ""))
    if not old_hosts or request.method not in FORWARDED_METHODS:
        return None
    path = request.scope["path"]
    if path.startswith(LEFT_AT_THE_OLD_ADDRESS):
        return None
    asked = host_names(request.headers.get("host", ""))
    home = public_app_url()
    if not asked or asked[0] not in old_hosts or asked[0] == urlsplit(home).hostname:
        return None
    query = f"?{request.url.query}" if request.url.query else ""
    return f"{home}{quote(path)}{query}"
