from __future__ import annotations

import logging
import os
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import parseaddr
from time import sleep
from typing import Any

import httpx

logger = logging.getLogger(__name__)

BREVO_SEND_URL = "https://api.brevo.com/v3/smtp/email"
BREVO_TIMEOUT_SECONDS = 20
# Quick answers that mean "not now". Time-outs (504, 522) are left out: whoever is waiting has waited long enough.
BREVO_BUSY = frozenset({429, 500, 502, 503})
# The waits before the second and the third try. Short, because someone may be waiting for the answer.
BREVO_PAUSES_SECONDS = (1, 3)


def _sender_address() -> str:
    """The From address: EMAIL_FROM, or SMTP_FROM for existing SMTP setups."""
    return os.environ.get("EMAIL_FROM") or os.environ.get("SMTP_FROM") or ""


def owner_address() -> str:
    """Where the site's owner reads mail: the published contact address, or else the address the site sends from."""
    contact = os.environ.get("PUBLIC_SUPPORT_EMAIL", "").strip()
    return contact if "@" in contact else parseaddr(_sender_address())[1]


def _brevo_configured() -> bool:
    return bool(os.environ.get("BREVO_API_KEY") and _sender_address())


def email_delivery_configured() -> bool:
    smtp_ready = all(os.environ.get(name) for name in ("SMTP_HOST", "SMTP_FROM"))
    return _brevo_configured() or smtp_ready


def _ask_brevo(payload: dict[str, Any]) -> httpx.Response:
    headers = {"api-key": os.environ["BREVO_API_KEY"], "accept": "application/json"}
    return httpx.post(BREVO_SEND_URL, json=payload, headers=headers, timeout=BREVO_TIMEOUT_SECONDS)


def _post_to_brevo(payload: dict[str, Any]) -> httpx.Response:
    """Brevo's answer. While it is busy or out of reach it is asked again, as that often passes in seconds."""
    for pause in BREVO_PAUSES_SECONDS:
        try:
            response = _ask_brevo(payload)
            if response.status_code not in BREVO_BUSY:
                return response
            problem = f"HTTP {response.status_code}"
        except httpx.ConnectError as exc:
            problem = f"no connection: {exc}"
        logger.warning("Brevo did not take an email (%s). Trying again in %s s.", problem, pause)
        sleep(pause)
    return _ask_brevo(payload)


def _send_via_brevo(recipient: str, subject: str, body: str, reply_to: str | None) -> None:
    """Send over Brevo's HTTPS API. Hosts that block SMTP ports (Render's free plan) still allow 443."""
    name, address = parseaddr(_sender_address())
    payload = {
        "sender": {"email": address, **({"name": name} if name else {})},
        "to": [{"email": recipient}],
        "subject": subject,
        "textContent": body,
        **({"replyTo": {"email": reply_to}} if reply_to else {}),
    }
    try:
        response = _post_to_brevo(payload)
    except httpx.HTTPError as exc:
        logger.exception("Could not reach Brevo to deliver transactional email.")
        raise RuntimeError("Transactional email delivery failed.") from exc
    if response.status_code >= 300:
        # Brevo's error body names the problem (e.g. unverified sender) and never echoes the key.
        logger.error("Brevo rejected transactional email: HTTP %s %s", response.status_code, response.text[:300])
        raise RuntimeError("Transactional email delivery failed.")


def send_email(recipient: str, subject: str, body: str, reply_to: str | None = None) -> None:
    if _brevo_configured():
        _send_via_brevo(recipient, subject, body, reply_to)
        return

    host = os.environ.get("SMTP_HOST")
    sender = os.environ.get("SMTP_FROM")
    if not host or not sender:
        raise RuntimeError("Email delivery is not configured.")

    message = EmailMessage()
    message["From"] = sender
    message["To"] = recipient
    message["Subject"] = subject
    if reply_to:
        message["Reply-To"] = reply_to
    message.set_content(body)

    port = int(os.environ.get("SMTP_PORT", "587"))
    username = os.environ.get("SMTP_USERNAME")
    password = os.environ.get("SMTP_PASSWORD")
    use_ssl = os.environ.get("SMTP_USE_SSL", "").lower() == "true"

    try:
        if use_ssl:
            with smtplib.SMTP_SSL(host, port, context=ssl.create_default_context(), timeout=20) as server:
                if username:
                    server.login(username, password or "")
                server.send_message(message)
        else:
            with smtplib.SMTP(host, port, timeout=20) as server:
                server.starttls(context=ssl.create_default_context())
                if username:
                    server.login(username, password or "")
                server.send_message(message)
    except (OSError, smtplib.SMTPException) as exc:
        logger.exception("Could not deliver transactional email.")
        raise RuntimeError("Transactional email delivery failed.") from exc


def send_monthly_board_pack_email(
    recipient: str,
    company_name: str,
    pain_points: list[dict[str, Any]] | None,
    download_links: dict[str, str],
    checks: str,
) -> bool:
    """Emails the monthly Board Pack with up to three points to look at and what the software's checks found."""
    if not email_delivery_configured():
        logger.info("[MOCK EMAIL] Monthly Board Pack generated for %s (recipient %s).", company_name, recipient)
        return True

    pain_lines = []
    if pain_points:
        for idx, p in enumerate(pain_points[:3], start=1):
            category = p.get("category", "Operational")
            summary = p.get("summary", "Metric divergence")
            remedy = p.get("growth_prescription", "Review capital allocation")
            pain_lines.append(f"{idx}. [{category}] {summary}\n   Action: {remedy}")
    else:
        pain_lines.append("No points were flagged.")

    pains_formatted = "\n".join(pain_lines)
    links_formatted = "\n".join(f"- {k}: {v}" for k, v in download_links.items())

    subject = f"Board Pack and valuation: {company_name}"
    body = f"""Dear Executive Leadership,

Your monthly Board Pack and valuation report for {company_name} is ready. It was built from the accounts in your connected accounting system.

POINTS TO LOOK AT:
------------------------------------------------------
{pains_formatted}

DOWNLOADS:
------------------------------------------------------
{links_formatted}

{checks}.
These are automatic checks run by the software, not an audit of the accounts.

Sincerely,
Parvouch
"""
    try:
        send_email(recipient, subject, body)
        return True
    except Exception as exc:
        logger.warning("Could not send Board Pack email: %s", exc)
        return False
