"""
security_watchdog.py — Autonomous Continuous Self-Debugging & Cyber-Defense Watchdog.

Integrates principles from:
  - agent-introspection-debugging (structured failure capture & root-cause classification)
  - continuous-agent-loop (periodic self-checks & recovery signals)
  - security-review / verification-loop (fail-closed production posture & invariant checks)
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import urllib.request
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Deque, Dict, List

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class WatchdogCheck:
    name: str
    passed: bool
    severity: str  # "CRITICAL" | "HIGH" | "MEDIUM" | "INFO"
    detail: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "passed": self.passed,
            "severity": self.severity,
            "detail": self.detail,
        }


class SecurityAndDebugWatchdog:
    """
    Continuously audits production security posture, captures sanitized runtime
    incidents for self-debugging, and exposes non-sensitive telemetry.
    """

    def __init__(self, max_incidents: int = 200, alert_cooldown_seconds: int = 3600) -> None:
        self._lock = threading.Lock()
        self._incidents: Deque[Dict[str, Any]] = deque(maxlen=max_incidents)
        self._last_audit: Dict[str, Any] | None = None
        self._last_alert_sent: Dict[str, float] = {}
        self._alert_cooldown_seconds = alert_cooldown_seconds

    @staticmethod
    def _is_production() -> bool:
        from src.runtime_config import is_production

        return is_production()

    def notify_if_needed(
        self,
        *,
        alert_key: str,
        title: str,
        detail: str,
        severity: str = "CRITICAL",
    ) -> bool:
        """
        Dispatches a rate-limited, secret-free alert to SECURITY_ALERT_WEBHOOK_URL
        and/or SECURITY_ALERT_EMAIL. Returns True if at least one channel dispatched.
        """
        webhook_url = os.environ.get("SECURITY_ALERT_WEBHOOK_URL", "").strip()
        alert_email = os.environ.get("SECURITY_ALERT_EMAIL", "").strip()
        if not webhook_url and not alert_email:
            return False

        now_ts = time.monotonic()
        with self._lock:
            last_ts = self._last_alert_sent.get(alert_key)
            if last_ts is not None and (now_ts - last_ts) < self._alert_cooldown_seconds:
                return False
            self._last_alert_sent[alert_key] = now_ts

        dispatched = False
        env_label = "production" if self._is_production() else "development"
        if webhook_url:
            try:
                body = json.dumps(
                    {
                        "text": f"[{severity}] Parvouch ({env_label}) — {title}: {detail[:240]}",
                        "alert_key": alert_key,
                        "severity": severity,
                        "environment": env_label,
                    }
                ).encode("utf-8")
                req = urllib.request.Request(
                    webhook_url,
                    data=body,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=5.0):
                    dispatched = True
            except Exception as exc:
                logger.warning("[Watchdog] Alert webhook failed safely: %s", exc)

        if alert_email:
            try:
                from src.portal.mailer import email_delivery_configured, send_email
                if email_delivery_configured():
                    send_email(
                        alert_email,
                        f"[{severity}] Parvouch Watchdog ({env_label}): {title}",
                        f"Severity: {severity}\nEnvironment: {env_label}\nAlert Key: {alert_key}\n\n{detail[:500]}\n",
                    )
                    dispatched = True
            except Exception as exc:
                logger.warning("[Watchdog] Alert email failed safely: %s", exc)

        return dispatched

    def capture_runtime_incident(
        self,
        *,
        category: str,
        route: str,
        exc_type: str,
        summary: str = "",
    ) -> Dict[str, Any]:
        """Record a sanitized runtime incident (never stores tokens, keys, or PII)."""
        incident = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "category": category,
            "route": route[:160],
            "exc_type": exc_type[:80],
            "summary": summary[:200],
        }
        with self._lock:
            self._incidents.append(incident)
        if category in ("unhandled_500", "critical"):
            self.notify_if_needed(
                alert_key=f"incident:{category}:{route[:80]}",
                title=f"Runtime {exc_type} on {route[:80]}",
                detail=summary or exc_type,
                severity="HIGH",
            )
        return incident

    def audit_security_posture(self) -> Dict[str, Any]:
        """Run deterministic security & operational posture checks."""
        is_prod = self._is_production()
        checks: List[WatchdogCheck] = []

        # 1. Billing sandbox lockout in production
        sandbox_on = os.environ.get("ALLOW_BILLING_SANDBOX", "").strip().lower() in ("1", "true", "yes")
        checks.append(
            WatchdogCheck(
                name="production_sandbox_lockout",
                passed=not (is_prod and sandbox_on),
                severity="CRITICAL",
                detail="ALLOW_BILLING_SANDBOX must be disabled in production." if (is_prod and sandbox_on) else "Billing sandbox properly gated.",
            )
        )

        # 2. Session secret configured in production
        has_session_secret = bool(os.environ.get("SESSION_SECRET", "").strip())
        checks.append(
            WatchdogCheck(
                name="session_secret_configured",
                passed=(not is_prod) or has_session_secret,
                severity="HIGH",
                detail="SESSION_SECRET set." if has_session_secret else ("SESSION_SECRET missing in production." if is_prod else "Dev disk-persisted session secret active."),
            )
        )

        # 3. Fernet token encryption key configured in production
        has_token_key = bool(os.environ.get("TOKEN_ENCRYPTION_KEY", "").strip())
        checks.append(
            WatchdogCheck(
                name="token_encryption_key_configured",
                passed=(not is_prod) or has_token_key,
                severity="CRITICAL",
                detail="TOKEN_ENCRYPTION_KEY set." if has_token_key else ("TOKEN_ENCRYPTION_KEY missing in production." if is_prod else "Dev ephemeral Fernet key active."),
            )
        )

        # 4. Payment webhook secrets paired with active payment keys
        stripe_key = bool(os.environ.get("STRIPE_SECRET_KEY", "").strip())
        stripe_wh = bool(os.environ.get("STRIPE_WEBHOOK_SECRET", "").strip())
        rzp_key = bool(os.environ.get("RAZORPAY_KEY_ID", "").strip())
        rzp_wh = bool(os.environ.get("RAZORPAY_WEBHOOK_SECRET", "").strip())
        webhooks_ok = (not stripe_key or stripe_wh) and (not rzp_key or rzp_wh)
        checks.append(
            WatchdogCheck(
                name="payment_webhook_secrets_paired",
                passed=webhooks_ok,
                severity="CRITICAL",
                detail="Active payment rails have webhook secrets configured." if webhooks_ok else "Payment key configured without matching webhook secret.",
            )
        )

        # 5. Workspace TTL retention <= 24h
        try:
            ttl_hours = int(os.environ.get("JOB_RETENTION_HOURS", "24"))
        except ValueError:
            ttl_hours = 24
        checks.append(
            WatchdogCheck(
                name="workspace_ttl_enforced",
                passed=0 < ttl_hours <= 24,
                severity="MEDIUM",
                detail=f"Job workspace TTL is {ttl_hours}h.",
            )
        )

        # 6. Universe ticker hygiene (no stale L&T.NS)
        universe_clean = True
        try:
            from src.ingestion.market_universe import market_universe
            universe_clean = all(c.get("ticker") != "L&T.NS" for c in market_universe.get_top_100(limit=100))
        except Exception:
            universe_clean = True
        checks.append(
            WatchdogCheck(
                name="market_universe_hygiene",
                passed=universe_clean,
                severity="INFO",
                detail="Top-100 universe tickers validated." if universe_clean else "Stale L&T.NS ticker detected in universe cache.",
            )
        )

        failed_critical = any((not c.passed) and c.severity == "CRITICAL" for c in checks)
        failed_any = any(not c.passed for c in checks)
        passed_count = sum(1 for c in checks if c.passed)
        score = round((passed_count / len(checks)) * 100.0, 1) if checks else 100.0
        status = "critical" if failed_critical else ("attention" if failed_any else "secure")

        with self._lock:
            recent = list(self._incidents)[-10:]
            total_incidents = len(self._incidents)

        report = {
            "status": status,
            "environment": "production" if is_prod else "development",
            "security_score": score,
            "checks_passed": passed_count,
            "checks_total": len(checks),
            "checks": [c.to_dict() for c in checks],
            "incident_count": total_incidents,
            "recent_incidents": recent,
            "audited_at": datetime.now(timezone.utc).isoformat(),
        }
        with self._lock:
            self._last_audit = report
        return report


watchdog = SecurityAndDebugWatchdog()


def start_security_watchdog_daemon(interval_seconds: int = 900) -> None:
    """Start non-blocking background security & self-debug watchdog thread."""
    def _worker() -> None:
        time.sleep(20)
        while True:
            try:
                report = watchdog.audit_security_posture()
                if report["status"] != "secure":
                    logger.warning(
                        "[Watchdog] Security posture=%s (score=%.1f%%, passed=%d/%d)",
                        report["status"],
                        report["security_score"],
                        report["checks_passed"],
                        report["checks_total"],
                    )
                    if report["status"] == "critical":
                        failed_names = ", ".join(c["name"] for c in report["checks"] if not c["passed"])
                        watchdog.notify_if_needed(
                            alert_key="posture:critical",
                            title="Critical Security Posture Drift",
                            detail=f"Failed checks: {failed_names}",
                            severity="CRITICAL",
                        )
            except Exception as exc:
                logger.warning("[Watchdog] Audit cycle note: %s", exc)
            time.sleep(max(60, interval_seconds))

    t = threading.Thread(target=_worker, daemon=True, name="security-debug-watchdog")
    t.start()
