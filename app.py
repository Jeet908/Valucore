from __future__ import annotations

import asyncio
import functools
import hashlib
from concurrent.futures import ThreadPoolExecutor
import hmac
import html
import logging
import os
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from src.ingestion.live_web_scraper import DOMAIN_CATALOG
from src.portal import api_keys, auth, billing, datalake_routes, diagnostics_routes, erp_routes, firm, index_routes, jobs, saml_sso, verify_routes
from src.portal.database import database_ready, get_storage_backend, init_database, utc_now
from src.portal.mailer import email_delivery_configured
from src.runtime_config import (
    DEFAULT_PUBLIC_URL,
    is_production as runtime_is_production,
    on_managed_platform,
    public_app_url,
)
from src.portal.security import SESSION_COOKIE, load_session_secret
from src.observability.telemetry import sla_tracker
from src.observability.security_watchdog import start_security_watchdog_daemon, watchdog
from src.storage.object_store import check_object_storage_connectivity, is_s3_configured
from src.workers.celery_app import check_redis_connectivity

PROJECT_ROOT = Path(__file__).resolve().parent
logger = logging.getLogger(__name__)
is_production = runtime_is_production()

app = FastAPI(
    title="ValuCore",
    description="Deterministic financial modeling, institutional company valuation, and subscription management.",
    version="2.0.0",
    docs_url=None if is_production else "/docs",
    redoc_url=None if is_production else "/redoc",
    openapi_url=None if is_production else "/openapi.json",
)

raw_allowed = os.environ.get("ALLOWED_HOSTS", "*")
allowed_hosts: list[str] = []
for h in raw_allowed.split(","):
    clean = h.strip().lower()
    if "://" in clean:
        clean = clean.split("://", 1)[1]
    clean = clean.split("/")[0].split(":")[0]
    if clean:
        allowed_hosts.append(clean)

# On a managed host (Railway, Render, ...) or with a wildcard, the platform edge router handles host routing
if "*" in allowed_hosts or not allowed_hosts or on_managed_platform():
    allowed_hosts = ["*"]
else:
    for default_h in ["localhost", "127.0.0.1", "testserver", "*.up.railway.app", "*.railway.app", "*.railway.internal", "*.onrender.com"]:
        if default_h not in allowed_hosts:
            allowed_hosts.append(default_h)

if allowed_hosts != ["*"]:
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)
app.add_middleware(
    SessionMiddleware,
    secret_key=load_session_secret(),
    session_cookie=SESSION_COOKIE,
    max_age=60 * 60 * 24 * 14,
    same_site="lax",
    https_only=is_production,
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if is_production:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; script-src 'self' 'unsafe-inline' https://checkout.razorpay.com https://js.stripe.com https://unpkg.com https://cdnjs.cloudflare.com https://cdn.jsdelivr.net; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://unpkg.com; font-src 'self' https://fonts.gstatic.com data:; connect-src 'self' https://api.razorpay.com https://api.stripe.com; "
        "frame-src 'self' https://api.razorpay.com https://checkout.razorpay.com https://js.stripe.com https://hooks.stripe.com https://checkout.stripe.com; "
        "img-src 'self' data: https://*.razorpay.com https://*.stripe.com; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'self'",
    )
    if request.url.path in ("/", "/app") or request.url.path.startswith("/static/") or request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response


app.include_router(auth.router)
app.include_router(saml_sso.router)
app.include_router(billing.router)
app.include_router(jobs.router)
app.include_router(erp_routes.router)
app.include_router(api_keys.router)
app.include_router(firm.router)
app.include_router(diagnostics_routes.router)
app.include_router(datalake_routes.router)
app.include_router(index_routes.router)
app.include_router(verify_routes.router)


# One dedicated thread for watchdog alerts: incidents are captured in the order they
# happened, and a burst of slow alerts can't starve the shared default executor.
_ALERT_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="watchdog-alert")


@app.exception_handler(Exception)
async def unhandled_global_exception_handler(request: Request, exc: Exception):
    logger.exception("Unhandled server exception on %s %s: %s", request.method, request.url.path, exc)
    # Alerting may call a webhook and the mail provider; run it off the event loop and
    # don't wait for it, so a slow provider never delays this or any other request.
    asyncio.get_running_loop().run_in_executor(
        _ALERT_EXECUTOR,
        functools.partial(
            watchdog.capture_runtime_incident,
            category="unhandled_500",
            route=request.url.path,
            exc_type=type(exc).__name__,
            summary=str(exc) if not is_production else "Masked in production",
        ),
    )
    detail = "Internal server error." if is_production else f"{type(exc).__name__}: {str(exc)}"
    return JSONResponse(
        status_code=500,
        content={"detail": detail},
    )

STATIC_DIR = PROJECT_ROOT / "src" / "portal" / "static"
STATIC_DIR.mkdir(parents=True, exist_ok=True)

_static_mounted = False
try:
    import aiofiles  # Verify aiofiles runtime availability
    from fastapi.staticfiles import StaticFiles
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    _static_mounted = True
    logger.info("[*] StaticFiles mounted successfully at /static")
except Exception as exc:
    logger.warning("FastAPI StaticFiles mount bypassed (%s). Enabling native fallback handler.", exc)

if not _static_mounted:
    @app.get("/static/{file_path:path}")
    async def serve_static_fallback(file_path: str):
        safe_path = (STATIC_DIR / file_path).resolve()
        if not safe_path.is_relative_to(STATIC_DIR.resolve()) or not safe_path.is_file():
            raise HTTPException(status_code=404, detail="Static asset not found.")
        media_type = "application/javascript" if safe_path.suffix == ".js" else (
            "text/css" if safe_path.suffix == ".css" else (
                "application/json" if safe_path.suffix == ".json" else "application/octet-stream"
            )
        )
        return Response(
            content=safe_path.read_bytes(),
            media_type=f"{media_type}; charset=utf-8" if "text" in media_type or "javascript" in media_type else media_type,
            headers={
                "Cache-Control": "no-cache, no-store, must-revalidate, max-age=0",
                "Pragma": "no-cache",
                "Expires": "0",
                "X-Content-Type-Options": "nosniff",
            },
        )


ORIGIN_AUTH_HEADER = "x-origin-auth"
# Render's own health check reaches the app directly, so it never carries the header.
ORIGIN_LOCK_EXEMPT_PATHS = frozenset({"/api/v1/health"})


def origin_lock_allows(path: str, presented: str | None, secret: str) -> bool:
    """Whether a request may reach the app when the origin lock is on.

    With ORIGIN_AUTH_SECRET set, Cloudflare adds that secret as a request header
    (a Transform Rule), so only traffic that came through Cloudflare carries it.
    That is what makes TRUST_CLOUDFLARE safe: a caller who finds the Render address
    can no longer send a forged CF-Connecting-IP straight to the app.
    """
    if not secret or path in ORIGIN_LOCK_EXEMPT_PATHS:
        return True
    return hmac.compare_digest((presented or "").encode(), secret.encode())


@app.middleware("http")
async def origin_lock_middleware(request: Request, call_next):
    secret = os.environ.get("ORIGIN_AUTH_SECRET", "").strip()
    if not origin_lock_allows(request.url.path, request.headers.get(ORIGIN_AUTH_HEADER), secret):
        return Response("Not found", status_code=404, media_type="text/plain")
    return await call_next(request)


@app.middleware("http")
async def public_api_cors_middleware(request: Request, call_next):
    if request.url.path.startswith("/api/v1/public/"):
        origin = request.headers.get("origin")
        # Only origins we actually control. Never hard-code domains we do not own:
        # whoever registers them would become a trusted CORS origin.
        allowed_origins = {DEFAULT_PUBLIC_URL, public_app_url()}
        extra_cors = os.environ.get("CORS_ALLOWED_ORIGINS", "")
        for item in extra_cors.split(","):
            clean_o = item.strip().rstrip("/")
            if clean_o:
                allowed_origins.add(clean_o)

        if request.method == "OPTIONS":
            if origin in allowed_origins:
                resp = Response(status_code=200)
                resp.headers["Access-Control-Allow-Origin"] = origin
                resp.headers["Access-Control-Allow-Methods"] = "GET, OPTIONS"
                resp.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
                resp.headers["Vary"] = "Origin"
                return resp
            return Response(status_code=403)

        response = await call_next(request)
        if origin in allowed_origins:
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Access-Control-Allow-Methods"] = "GET, OPTIONS"
            response.headers["Vary"] = "Origin"
        return response
    return await call_next(request)

# OpenTelemetry FastAPI Auto-Instrumentation (safe no-op when package not installed)
try:
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    FastAPIInstrumentor.instrument_app(app)
except Exception:
    pass


def _read_page(filename: str) -> str:
    page = PROJECT_ROOT / "src" / "portal" / filename
    if not page.is_file():
        raise HTTPException(status_code=500, detail=f"{filename} is missing from the deployment image.")
    # Pages are written against the default address; serve them with the configured one
    # so canonical/OG/SEO links follow the domain without editing HTML.
    return page.read_text(encoding="utf-8").replace(DEFAULT_PUBLIC_URL, public_app_url())


# Links issued before the landing page existed (email verification, password reset,
# checkout returns) point at "/?..."; keep them working by forwarding to the app.
_LEGACY_APP_QUERY_KEYS = frozenset({"verify_email", "reset_password", "checkout", "mock_stripe_checkout", "portal", "session_id"})


@app.get("/", response_class=HTMLResponse)
async def serve_landing(request: Request):
    """Public marketing page; the product itself lives at /app."""
    if _LEGACY_APP_QUERY_KEYS.intersection(request.query_params.keys()):
        return RedirectResponse(url=f"/app?{request.url.query}", status_code=307)
    return _read_page("landing.html")


@app.get("/app", response_class=HTMLResponse)
async def serve_portal():
    return _read_page("index.html")


@app.get("/verify", response_class=HTMLResponse)
async def serve_verify():
    """Public page: check a ValuCore report against its fingerprint."""
    return _read_page("verify.html")


@app.get("/pricing", response_class=HTMLResponse)
async def serve_pricing():
    """Plans and common questions, kept off the home page."""
    return _read_page("pricing.html")


@app.get("/tools/rule-11ua-calculator", response_class=HTMLResponse)
async def serve_rule_11ua_calculator():
    """Free Rule 11UA net-asset calculator (runs entirely in the browser)."""
    return _read_page("rule_11ua_calculator.html")


@app.get("/tools/dcf-calculator", response_class=HTMLResponse)
async def serve_dcf_calculator():
    """Free private-company DCF calculator (runs entirely in the browser)."""
    return _read_page("dcf_calculator.html")


@app.get("/favicon.ico", include_in_schema=False)
async def serve_favicon():
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
        '<rect width="32" height="32" rx="8" fill="#059669"/>'
        '<path d="M9 10.5L16 22.5L23 10.5" fill="none" stroke="#ffffff" stroke-width="2.8" '
        'stroke-linecap="round" stroke-linejoin="round"/>'
        '<circle cx="16" cy="11" r="1.9" fill="#A7F3D0"/></svg>'
    )
    return Response(content=svg, media_type="image/svg+xml", headers={"Cache-Control": "public, max-age=86400"})


SITEMAP_PAGES: tuple[tuple[str, str, str], ...] = (
    ("/", "daily", "1.0"),
    ("/app", "daily", "0.8"),
    ("/tools/rule-11ua-calculator", "monthly", "0.7"),
    ("/tools/dcf-calculator", "monthly", "0.7"),
    ("/pricing", "monthly", "0.8"),
    ("/verify", "monthly", "0.6"),
    ("/terms", "monthly", "0.3"),
    ("/privacy", "monthly", "0.3"),
)


@app.get("/robots.txt", include_in_schema=False)
async def serve_robots_txt():
    # The configured public URL, never the request Host header (which a client controls).
    body = f"User-agent: *\nAllow: /\nDisallow: /api/\nSitemap: {public_app_url()}/sitemap.xml\n"
    return Response(content=body, media_type="text/plain; charset=utf-8")


@app.get("/sitemap.xml", include_in_schema=False)
async def serve_sitemap_xml():
    from xml.sax.saxutils import escape  # nosec B406 - escaping only, no XML parsing

    base = public_app_url()
    entries = "".join(
        f"  <url><loc>{escape(base + path)}</loc><changefreq>{freq}</changefreq><priority>{priority}</priority></url>\n"
        for path, freq, priority in SITEMAP_PAGES
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{entries}</urlset>\n"
    )
    return Response(content=xml, media_type="application/xml; charset=utf-8")


@app.get("/benchmarks")
@app.get("/indices")
@app.get("/indices/{sector_slug}")
@app.get("/embed/{rest_of_path:path}")
async def redirect_unfinished_routes():
    """Cleanly redirects legacy or unfinished public SEO/embed routes to the commercial portal."""
    return RedirectResponse(url="/app", status_code=307)


@app.get("/api/v1/health")
async def health_check():
    db_ok = True
    try:
        db_ok = database_ready()
    except Exception as exc:
        db_ok = False
        logger.warning("Database health ping notice: %s", exc)

    return {
        "status": "online" if db_ok else "degraded",
        "service": "ValuCore Analytics",
        "domains_supported": list(DOMAIN_CATALOG.keys()),
        "features": {
            "database": db_ok,
            "email_verification": email_delivery_configured(),
            "google_sign_in": bool(os.environ.get("GOOGLE_CLIENT_ID") and os.environ.get("GOOGLE_CLIENT_SECRET")),
            "stripe": bool(os.environ.get("STRIPE_SECRET_KEY") or getattr(billing, "STRIPE_AVAILABLE", False)),
            "razorpay": bool(
                os.environ.get("RAZORPAY_KEY_ID")
                and os.environ.get("RAZORPAY_KEY_SECRET")
                and os.environ.get("RAZORPAY_WEBHOOK_SECRET")
                and os.environ.get("RAZORPAY_PLAN_ID_PRO")
                and os.environ.get("RAZORPAY_PLAN_ID_BUSINESS")
            ),
            "saml_sso": True,
            "storage_backend": get_storage_backend(),
            "redis": check_redis_connectivity(),
            "object_storage": check_object_storage_connectivity() if is_s3_configured() else "local",
            "telemetry_sla": sla_tracker.get_summary(),
        },
    }


@app.get("/api/v1/health/sla")
async def health_sla():
    """Returns real-time SLA metrics, 99.9% availability, and upstream schema drift events."""
    return sla_tracker.get_summary()


def _require_ops_admin(request: Request) -> None:
    admin_token = os.environ.get("ADMIN_API_TOKEN", "").strip()
    if is_production or admin_token:
        auth_header = request.headers.get("authorization", "")
        bearer = auth_header[7:].strip() if auth_header.startswith("Bearer ") else ""
        header_tok = request.headers.get("x-admin-token", "").strip() or bearer
        if not admin_token:
            raise HTTPException(status_code=503, detail="Admin operations endpoint is not configured.")
        if not header_tok or not hmac.compare_digest(header_tok, admin_token):
            raise HTTPException(status_code=403, detail="Admin authorization required.")


@app.get("/api/v1/health/security-watchdog")
async def health_security_watchdog(request: Request):
    """Returns continuous security posture & self-debug watchdog status."""
    _require_ops_admin(request)
    report = watchdog.audit_security_posture()
    if is_production:
        report = {k: v for k, v in report.items() if k != "recent_incidents"}
    return report


_LEGAL_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>{title} | ValuCore</title>
    <link rel="icon" href="/favicon.ico">
    <link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Newsreader:opsz,wght@6..72,500&family=IBM+Plex+Sans:wght@400;500;600&family=IBM+Plex+Mono:wght@500&family=Caveat:wght@600&display=swap">
    <link rel="stylesheet" href="/static/landing.css?v=7">
    <link rel="stylesheet" href="/static/buttons.css?v=1">
    <link rel="stylesheet" href="/static/doodles.css?v=4">
    <script src="/static/doodles.js?v=2" defer></script>
    <link rel="stylesheet" href="/static/site-chrome.css?v=1">
    <script type="module" src="/static/site-chrome.js?v=1"></script>
</head>
<body class="page">
    <header class="topbar">
        <div class="wrap topbar-row">
            <a class="brand" href="/" aria-label="ValuCore home">
                <svg viewBox="0 0 40 40" aria-hidden="true"><path class="draw" d="M8 10 L20 31 L32 10"/><path class="draw" d="M5 35 C 14 33, 26 37, 36 34"/></svg>
                <span>ValuCore</span>
            </a>
            <nav aria-label="Primary">
                <a href="/pricing">Pricing</a>
                <a href="/tools/dcf-calculator">Free calculators</a>
                <a href="/app">Sign in</a>
            </nav>
            <a class="btn btn-small" href="/app">Start free</a>
        </div>
    </header>
    <main class="legal">
        <h1>{title}</h1>
        <svg class="doodle doodle-stamp-legal sway" viewBox="0 0 120 120" aria-hidden="true"><path class="draw ink-red" d="M60 8 C90 8 112 30 112 60 C112 90 90 112 60 112 C30 112 8 90 8 60 C8 32 28 10 58 8"/><path class="draw ink-red" d="M60 22 C82 22 98 38 98 60 C98 82 82 98 60 98 C38 98 22 82 22 60 C22 38 38 22 62 22"/><path class="draw" d="M40 62 L54 74 L82 44"/></svg>
        <p class="legal-meta">Service operator: {operator}. Contact: {contact}.</p>
        <ol>{clauses}</ol>
        <svg class="doodle-signoff" viewBox="0 0 200 50" aria-hidden="true"><path class="draw" d="M6 34 C20 6 34 6 30 30 C27 46 44 40 54 22 C60 12 66 20 62 32 C70 18 82 14 84 30 C86 40 98 30 108 26 C130 18 150 40 194 28"/></svg>
    </main>
    <footer class="site-footer">
        <div class="wrap footer-row">
            <p>ValuCore, valuation software for professionals. Not investment advice.</p>
            <nav aria-label="Footer"><a href="/pricing">Pricing</a><a href="/verify">Verify a report</a><a href="/tools/rule-11ua-calculator">Rule 11UA calculator</a><a href="/tools/dcf-calculator">DCF calculator</a><a href="/terms">Terms</a><a href="/privacy">Privacy</a><a href="/app">App</a></nav>
        </div>
    </footer>
</body>
</html>
"""


def _legal_page(title: str, paragraphs: list[str]) -> str:
    legal_name = html.escape(os.environ.get("PUBLIC_LEGAL_NAME", "ValuCore"))
    email = os.environ.get("PUBLIC_SUPPORT_EMAIL", "").strip()
    contact = (
        f'<a href="mailto:{html.escape(email)}">{html.escape(email)}</a>'
        if "@" in email
        else 'not published yet'
    )
    clauses = "".join(f"<li>{html.escape(paragraph)}</li>" for paragraph in paragraphs)
    return _LEGAL_TEMPLATE.format(
        title=html.escape(title),
        operator=legal_name,
        contact=contact,
        clauses=clauses,
    )


@app.get("/terms", response_class=HTMLResponse)
async def terms_of_service():
    gov_law = os.environ.get("PUBLIC_GOVERNING_LAW", "applicable commercial law of the operator's principal place of business")
    return _legal_page(
        "Terms of Service",
        [
            "ValuCore provides institutional financial modeling tools and automated valuation analysis for informational and decision-support purposes only. Nothing generated by ValuCore constitutes investment, legal, tax, or accounting advice, or an offer or recommendation to buy or sell any security.",
            "Market data, third-party feeds, and uploaded financial statements may contain delays, omissions, or classification differences. You remain solely responsible for reviewing source inputs, modeling assumptions, and outputs before making financial or commercial decisions.",
            "Paid subscriptions renew automatically at the billing interval selected at checkout (plus applicable taxes such as GST/VAT where required). You may cancel at any time from your account billing portal; cancellations take effect at the end of the current paid billing period, and fees already billed are non-refundable except where required by applicable consumer law.",
            f"To the maximum extent permitted by law, ValuCore's aggregate liability arising out of or relating to the service is limited to the subscription fees paid by you in the twelve (12) months preceding the claim. These terms are governed by {gov_law}.",
        ],
    )


@app.get("/privacy", response_class=HTMLResponse)
async def privacy_notice():
    retention_hours = int(os.environ.get("JOB_RETENTION_HOURS", "24"))
    return _legal_page(
        "Privacy Notice",
        [
            "ValuCore processes account registration details, subscription records, usage telemetry, uploaded financial statements, and generated valuation deliverables solely to operate, secure, and support the service. Client-uploaded files and job outputs are logically isolated per tenant.",
            "Payment credentials are collected and processed directly by our PCI-compliant payment processors (Stripe and/or Razorpay); ValuCore does not store raw credit card numbers or banking credentials.",
            f"Uploaded source files and temporary job workspaces are automatically purged on a rolling {retention_hours}-hour retention schedule. Account metadata and billing audit logs are retained while your account remains active or as required by tax and accounting regulations. You may request account deletion or data export at any time via your account settings or support contact.",
            "Core infrastructure subprocessors include cloud hosting (Railway), managed object storage (S3/R2 when enabled), transactional email delivery, and payment processing (Stripe / Razorpay), with appropriate encryption in transit (TLS) and tenant-scoped access controls.",
        ],
    )


@app.get("/api/v1/market/top100")
async def get_market_top100(
    sector: str | None = Query(default=None, description="Optional GICS sector filter"),
    limit: int = Query(default=100, ge=1, le=100),
):
    from src.ingestion.market_universe import market_universe
    champions = market_universe.get_top_100(sector=sector, limit=limit)
    return {
        "status": "success",
        "total": len(champions),
        "sector_filter": sector,
        "updated_at": market_universe._last_synced_at.isoformat() if market_universe._last_synced_at else utc_now().isoformat(),
        "champions": champions,
    }


@app.get("/api/v1/market/sectors")
async def get_market_sectors():
    from src.ingestion.market_universe import market_universe
    return {
        "status": "success",
        "sectors": market_universe.get_sectors(),
    }


@app.get("/api/v1/market/search")
async def search_market_universe(
    q: str = Query(default="", max_length=64),
    sector: str | None = Query(default=None),
    limit: int = Query(default=10, ge=1, le=25),
):
    from src.ingestion.market_universe import market_universe
    results = market_universe.search(query=q, sector=sector, limit=limit)
    return {
        "status": "success",
        "query": q,
        "total_results": len(results),
        "results": results,
    }


@app.post("/api/v1/market/sync")
async def sync_market_universe_endpoint(request: Request):
    _require_ops_admin(request)
    from src.ingestion.market_universe import market_universe
    res = market_universe.sync_market_data(force=True)
    return res


_DAILY_PREVIEW_CACHE: dict[str, Any] = {}


@app.get("/api/v1/market/daily-preview")
async def get_daily_stochastic_preview():
    """Returns a deterministic 24-hour rotating Top-100 benchmark 3-tier (Bear/Base/Bull) preview."""
    today_key = utc_now().strftime("%Y-%m-%d")
    if _DAILY_PREVIEW_CACHE.get("as_of_date") == today_key and "payload" in _DAILY_PREVIEW_CACHE:
        return _DAILY_PREVIEW_CACHE["payload"]

    try:
        from src.ingestion.market_universe import market_universe
        from src.ingestion.live_web_scraper import LiveWebScraper
        from financial_engine.engine import FinancialEngine

        champions = market_universe.get_top_100(limit=25)
        pick = champions[utc_now().date().toordinal() % len(champions)] if champions else {"ticker": "AAPL", "name": "Apple Inc."}
        ticker = pick["ticker"]

        scraper = LiveWebScraper()
        company_data, _, json_config_path = scraper.discover_and_extract(ticker=ticker)
        engine = FinancialEngine.from_json(json_config_path)
        cfg = engine.config
        model = engine.solve(run_mc=False, run_scenarios=True)

        base_price = float(model.value_per_share)
        base_wacc = float(model.wacc)
        rev_g = float(sum(cfg.assumptions.revenue_growth) / max(1, len(cfg.assumptions.revenue_growth)))
        ebitda_m = float(model.income_statement.ebitda_margin[-1]) if model.income_statement.ebitda_margin else 0.25

        bull_price = base_price * 1.22
        bear_price = base_price * 0.82
        if getattr(model, "scenarios", None) and hasattr(model.scenarios, "scenarios"):
            for sc in model.scenarios.scenarios:
                s_name = str(getattr(sc, "scenario_type", "")).lower()
                if "bull" in s_name:
                    bull_price = float(getattr(sc, "value_per_share", bull_price))
                elif "bear" in s_name:
                    bear_price = float(getattr(sc, "value_per_share", bear_price))

        payload = {
            "status": "success",
            "as_of_date": today_key,
            "ticker": company_data.get("ticker", ticker),
            "name": company_data.get("name", pick.get("name", ticker)),
            "currency": company_data.get("currency", "USD"),
            "bear": {
                "price": round(bear_price, 2),
                "vs_base_pct": round(((bear_price / base_price) - 1.0) * 100.0, 1) if base_price else -18.0,
                "wacc_pct": round((base_wacc + 0.005) * 100.0, 1),
                "rev_growth_pct": round(max(0.02, rev_g - 0.04) * 100.0, 1),
                "ebitda_margin_pct": round(max(0.05, ebitda_m - 0.04) * 100.0, 1),
            },
            "base": {
                "price": round(base_price, 2),
                "wacc_pct": round(base_wacc * 100.0, 1),
                "rev_growth_pct": round(rev_g * 100.0, 1),
                "ebitda_margin_pct": round(ebitda_m * 100.0, 1),
            },
            "bull": {
                "price": round(bull_price, 2),
                "vs_base_pct": round(((bull_price / base_price) - 1.0) * 100.0, 1) if base_price else 22.0,
                "wacc_pct": round(max(0.03, base_wacc - 0.005) * 100.0, 1),
                "rev_growth_pct": round((rev_g + 0.04) * 100.0, 1),
                "ebitda_margin_pct": round(min(0.85, ebitda_m + 0.035) * 100.0, 1),
            },
        }
        _DAILY_PREVIEW_CACHE["as_of_date"] = today_key
        _DAILY_PREVIEW_CACHE["payload"] = payload
        return payload
    except Exception as exc:
        logger.warning("Daily preview generation fallback triggered: %s", exc)
        return {
            "status": "fallback",
            "as_of_date": today_key,
            "ticker": "NVDA",
            "name": "NVIDIA Corporation",
            "currency": "USD",
            "bear": {"price": 175.40, "vs_base_pct": -18.2, "wacc_pct": 9.4, "rev_growth_pct": 4.0, "ebitda_margin_pct": 20.5},
            "base": {"price": 214.50, "wacc_pct": 8.8, "rev_growth_pct": 10.2, "ebitda_margin_pct": 25.0},
            "bull": {"price": 262.50, "vs_base_pct": 22.4, "wacc_pct": 8.3, "rev_growth_pct": 16.5, "ebitda_margin_pct": 28.5},
        }


init_database()


def _start_daily_background_refresh() -> None:
    """Non-blocking background refresh scheduler updating sector benchmarks; skipped if Celery Beat handles cron."""
    if os.environ.get("REDIS_URL"):
        logger.info("[*] Distributed Mode: Celery Beat handles 00:00 UTC daily benchmark refresh.")
        return

    import threading
    import time

    def _refresh_worker():
        time.sleep(15)  # Allow container startup to settle
        while True:
            try:
                logger.info("[*] Daily Background Refresh: syncing sector benchmarks and Top 100 universe...")
                from src.ingestion.market_universe import market_universe
                market_universe.sync_market_data(force=False)
            except Exception as exc:
                logger.warning("Daily background refresh cycle encountered non-fatal note: %s", exc)
            time.sleep(86400)  # 24 hours

    thread = threading.Thread(target=_refresh_worker, daemon=True, name="daily-benchmark-refresher")
    thread.start()


_start_daily_background_refresh()


def _start_workspace_ttl_purger() -> None:
    """Periodic daemon that purges expired tenant job workspaces from DATA_DIR (default 24h TTL)."""
    import threading
    import time

    def _purge_worker():
        time.sleep(10)
        while True:
            try:
                from src.portal.jobs import purge_expired_job_workspaces
                purge_expired_job_workspaces()
            except Exception as exc:
                logger.warning("Workspace TTL purge cycle encountered non-fatal note: %s", exc)
            time.sleep(3600)

    thread = threading.Thread(target=_purge_worker, daemon=True, name="workspace-ttl-purger")
    thread.start()


_start_workspace_ttl_purger()
start_security_watchdog_daemon(interval_seconds=int(os.environ.get("WATCHDOG_INTERVAL_SECONDS", "900")))


def server_options() -> dict:
    """Uvicorn settings. Proxy headers stay off: Uvicorn would otherwise trust a local peer
    and rewrite request.client from X-Forwarded-For before the app sees it. The app reads
    forwarded headers itself, only where a trusted proxy set them (see client_ip).
    """
    return {"host": "0.0.0.0", "reload": False, "proxy_headers": False}


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8000))
    workers_env = os.environ.get("WEB_CONCURRENCY")
    try:
        workers = max(1, min(int(workers_env), 2)) if workers_env else 1
    except ValueError:
        workers = 1
    print(f"[*] Starting ValuCore Analytics on 0.0.0.0:{port} (workers={workers})")
    if workers > 1:
        uvicorn.run("app:app", port=port, workers=workers, **server_options())
    else:
        uvicorn.run(app, port=port, **server_options())
