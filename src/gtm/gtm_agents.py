"""
gtm_agents.py — Multi-Agent Autonomous Go-To-Market (GTM) Pipeline.

Four specialized agents operating in sequence:
  1. ICPProspectingAgent: Loads & validates high-fit target firms (zero random selection).
  2. ProofAssetAgent: Computes live deterministic 0.000000e+00 benchmark receipts.
  3. OutreachComposerAgent: Generates personalized email & social payloads grounded in live receipts.
  4. DispatchAgent: Dispatches emails via src.portal.mailer with idempotent tracking (dry-run safe).
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.runtime_config import public_app_url

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_QUEUE_PATH = PROJECT_ROOT / "scripts" / "outreach_queue.json"
DEFAULT_SENT_LOG_PATH = PROJECT_ROOT / "scripts" / "outreach_sent_log.json"
DEFAULT_SUPPRESSION_PATH = PROJECT_ROOT / "scripts" / "outreach_suppression.json"


@dataclass(frozen=True)
class TargetFirm:
    firm_id: str
    name: str
    website: str
    segment: str
    decision_maker_title: str
    contact_email: str = ""
    pain_angle: str = ""

    def to_dict(self) -> Dict[str, str]:
        return {
            "firm_id": self.firm_id,
            "name": self.name,
            "website": self.website,
            "segment": self.segment,
            "decision_maker_title": self.decision_maker_title,
            "contact_email": self.contact_email,
            "pain_angle": self.pain_angle,
        }


DEFAULT_TARGET_FIRMS: List[TargetFirm] = [
    TargetFirm(
        firm_id="transique",
        name="Transique Corporate Advisors",
        website="https://transiqueadvisors.com",
        segment="IBBI Registered Valuer & Ind AS Advisory",
        decision_maker_title="Managing Partner / Director — Valuation",
        pain_angle="Tally/Zoho -> Ind AS Schedule III DCF working papers with a certificate ID anyone can check",
    ),
    TargetFirm(
        firm_id="acumen",
        name="Acumen Financial Consultancy",
        website="https://acumenfc.co.in",
        segment="IBBI Registered Valuer & M&A Advisory",
        decision_maker_title="Founding Partner / Valuation Lead",
        pain_angle="Eliminating manual BS plugs on M&A fairness opinions & impairment models",
    ),
    TargetFirm(
        firm_id="elite_valuation",
        name="Elite Valuation",
        website="https://elitevaluation.in",
        segment="Boutique M&A & DCF Valuation Advisory",
        decision_maker_title="Partner / Principal — Valuation & M&A",
        pain_angle="Cutting analyst turnaround on seller trial balances -> 8-tab Excel + PPTX deck",
    ),
    TargetFirm(
        firm_id="finval_research",
        name="FinVal Research",
        website="https://finvalresearch.in",
        segment="India-US Cross-Border Fractional CFO & Modeling",
        decision_maker_title="Founder / Head of Financial Modeling",
        pain_angle="Dual US GAAP / Ind AS 3-statement modeling & 10,000-path Monte Carlo VaR",
    ),
    TargetFirm(
        firm_id="jordensky",
        name="Jordensky",
        website="https://jordensky.com",
        segment="Tech-Forward Virtual CFO & Startup Advisory",
        decision_maker_title="Co-Founder / VP Finance",
        pain_angle="Read-only Tally/Zoho/QBO close -> board-ready DCF & DSO cash-trap diagnostics",
    ),
]


class ICPProspectingAgent:
    """Agent 1: Validates target firms from config or curated ICP roster."""

    def load_targets(self, targets_file: Optional[Path] = None) -> List[TargetFirm]:
        if targets_file and targets_file.is_file():
            raw = json.loads(targets_file.read_text(encoding="utf-8"))
            return [TargetFirm(**item) for item in raw if isinstance(item, dict) and item.get("name")]
        return list(DEFAULT_TARGET_FIRMS)


class ProofAssetAgent:
    """Agent 2: Runs the sample company through FinancialEngine and reports how its accounting checks came out."""

    def generate_proof(self) -> Dict[str, Any]:
        try:
            from financial_engine.engine import FinancialEngine

            model = FinancialEngine.from_template("kaveri_foods").solve(run_mc=True, mc_iterations=500)
            max_err = max((c.max_discrepancy for c in model.audit_certificate.checks), default=0.0)
            return {
                "audit_passed": bool(model.audit_certificate.is_valid),
                "gates_passed": sum(1 for c in model.audit_certificate.checks if c.passed),
                "gates_total": len(model.audit_certificate.checks),
                "max_discrepancy": f"{max_err:.6e}",
                "sample_value_per_share": round(float(model.value_per_share), 2),
                "generated_at": datetime.now(timezone.utc).isoformat(),
            }
        except Exception as exc:
            logger.warning("ProofAssetAgent failed closed: %s", exc)
            return {
                "audit_passed": False,
                "gates_passed": 0,
                "gates_total": 6,
                "max_discrepancy": "error",
                "sample_value_per_share": 0.0,
                "error": str(exc),
                "generated_at": datetime.now(timezone.utc).isoformat(),
            }


class OutreachComposerAgent:
    """Agent 3: Composes personalized zero-fluff outreach emails grounded in live proof metrics."""

    def compose(self, firms: List[TargetFirm], proof: Dict[str, Any], app_url: str) -> List[Dict[str, Any]]:
        largest = proof.get("max_discrepancy", "not checked")
        checks = f"{proof.get('gates_passed', 0)} of {proof.get('gates_total', 0)}"
        messages: List[Dict[str, Any]] = []

        for firm in firms:
            subject = f"Balance check on one anonymized {firm.name} trial balance"
            body = (
                f"Hi {firm.decision_maker_title} team at {firm.name},\n\n"
                f"For {firm.segment} mandates ({firm.pain_angle}), ValuCore converts raw "
                f"TallyPrime, Zoho Books, QBO, Xero, or NetSuite trial balances into a synchronized "
                f"8-tab live-formula Excel (.xlsx), PDF report, PPTX deck, and IC Memo in <30s.\n\n"
                f"What a run on our sample company gives:\n"
                f"- Accounting checks run by the software: {checks} passed (largest difference {largest})\n"
                f"- Risk & Diagnostics: 10,000-path Monte Carlo VaR + automatic flags for unusual results\n"
                f"- Authenticity: a SHA-256 certificate ID in every report + 24h workspace auto-purge\n\n"
                f"Complimentary Benchmark Offer: Reply with one anonymized .xlsx trial balance (company name removed) "
                f"and we will return the full 4-file pack within 24 hours—or test 1 free run at {app_url}.\n\n"
                f"To opt out of future notes, simply reply with 'unsubscribe'.\n\n"
                f"Regards,\nValuCore Team"
            )
            messages.append(
                {
                    "firm_id": firm.firm_id,
                    "firm_name": firm.name,
                    "website": firm.website,
                    "to_email": firm.contact_email,
                    "subject": subject,
                    "body": body,
                }
            )
        return messages


class DispatchAgent:
    """Agent 4: Idempotently dispatches composed emails via src.portal.mailer (dry-run by default)."""

    def __init__(
        self,
        sent_log_path: Path = DEFAULT_SENT_LOG_PATH,
        suppression_path: Optional[Path] = DEFAULT_SUPPRESSION_PATH,
    ) -> None:
        self.sent_log_path = sent_log_path
        self.suppression_path = suppression_path

    def _load_suppression(self) -> tuple[set[str], set[str]]:
        if not self.suppression_path or not self.suppression_path.is_file():
            return set(), set()
        data = json.loads(self.suppression_path.read_text(encoding="utf-8"))
        emails = {e.strip().lower() for e in data.get("emails", []) if isinstance(e, str) and e.strip()}
        domains = {d.strip().lower().lstrip("@") for d in data.get("domains", []) if isinstance(d, str) and d.strip()}
        return emails, domains

    def _load_sent_ids(self) -> tuple[set[str], set[str]]:
        if not self.sent_log_path.is_file():
            return set(), set()
        data = json.loads(self.sent_log_path.read_text(encoding="utf-8"))
        return set(data.get("sent_firm_ids", [])), {
            e.strip().lower() for e in data.get("sent_emails", []) if isinstance(e, str) and e.strip()
        }

    def _save_sent_ids(self, sent_ids: set[str], sent_emails: Optional[set[str]] = None) -> None:
        self.sent_log_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.sent_log_path.with_suffix(".tmp")
        tmp_path.write_text(
            json.dumps(
                {
                    "sent_firm_ids": sorted(sent_ids),
                    "sent_emails": sorted(sent_emails or set()),
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        os.replace(tmp_path, self.sent_log_path)

    def dispatch(
        self,
        messages: List[Dict[str, Any]],
        *,
        dry_run: bool = True,
        suppressed_emails: Optional[set[str]] = None,
        max_per_run: Optional[int] = None,
    ) -> Dict[str, Any]:
        from email.utils import parseaddr
        from src.portal.mailer import email_delivery_configured, send_email

        def _kill_switch_active() -> bool:
            return os.environ.get("GTM_KILL_SWITCH", "").strip().lower() in ("1", "true", "yes")

        if not dry_run and _kill_switch_active():
            return {
                "smtp_configured": email_delivery_configured(),
                "dry_run": True,
                "total_messages": len(messages),
                "sent": 0,
                "dry_run_queued": 0,
                "skipped": len(messages),
                "aborted_reason": "kill_switch_active",
            }

        sent_ids, sent_emails = self._load_sent_ids()
        file_suppressed_emails, suppressed_domains = self._load_suppression()
        suppressed = {e.strip().lower() for e in (suppressed_emails or set()) if e} | file_suppressed_emails
        smtp_ready = email_delivery_configured()
        if not dry_run and not smtp_ready:
            return {
                "smtp_configured": False,
                "dry_run": True,
                "total_messages": len(messages),
                "sent": 0,
                "dry_run_queued": 0,
                "skipped": len(messages),
                "aborted_reason": "smtp_not_configured",
            }

        cap = max_per_run if max_per_run is not None else int(os.environ.get("GTM_MAX_EMAILS_PER_RUN", "25"))
        sent_count = 0
        skipped_count = 0
        dry_run_count = 0
        failed_count = 0

        for msg in messages:
            if not dry_run and _kill_switch_active():
                return {
                    "smtp_configured": smtp_ready,
                    "dry_run": False,
                    "total_messages": len(messages),
                    "sent": sent_count,
                    "dry_run_queued": dry_run_count,
                    "skipped": skipped_count + (len(messages) - sent_count - skipped_count - failed_count),
                    "failed": failed_count,
                    "aborted_reason": "kill_switch_active",
                }
            if not dry_run and cap > 0 and sent_count >= cap:
                return {
                    "smtp_configured": smtp_ready,
                    "dry_run": False,
                    "total_messages": len(messages),
                    "sent": sent_count,
                    "dry_run_queued": dry_run_count,
                    "skipped": skipped_count + (len(messages) - sent_count - skipped_count - failed_count),
                    "failed": failed_count,
                    "aborted_reason": "rate_limit_reached",
                }
            fid = msg["firm_id"]
            raw_to = (msg.get("to_email") or "").strip()
            _, parsed_email = parseaddr(raw_to)
            norm_email = parsed_email.strip().lower()
            email_domain = norm_email.split("@", 1)[1] if "@" in norm_email else ""
            subj = str(msg.get("subject") or "")
            if (
                fid in sent_ids
                or not norm_email
                or "@" not in norm_email
                or "\r" in raw_to
                or "\n" in raw_to
                or "\r" in subj
                or "\n" in subj
                or norm_email in suppressed
                or email_domain in suppressed_domains
                or norm_email in sent_emails
            ):
                skipped_count += 1
                continue
            if dry_run or not smtp_ready:
                dry_run_count += 1
                continue
            try:
                send_email(norm_email, subj, msg["body"])
                sent_ids.add(fid)
                sent_emails.add(norm_email)
                # Persist immediately per firm so mid-batch crashes never double-send on retry
                self._save_sent_ids(sent_ids, sent_emails)
                sent_count += 1
            except Exception as exc:
                logger.warning("GTM dispatch failed for %s (%s): %s", fid, norm_email, exc)
                failed_count += 1

        return {
            "smtp_configured": smtp_ready,
            "dry_run": dry_run,
            "total_messages": len(messages),
            "sent": sent_count,
            "dry_run_queued": dry_run_count,
            "skipped": skipped_count,
            "failed": failed_count,
        }


def run_gtm_pipeline(
    *,
    targets_file: Optional[Path] = None,
    queue_out_path: Path = DEFAULT_QUEUE_PATH,
    sent_log_path: Path = DEFAULT_SENT_LOG_PATH,
    suppression_path: Optional[Path] = DEFAULT_SUPPRESSION_PATH,
    suppressed_emails: Optional[set[str]] = None,
    app_url: Optional[str] = None,
    dry_run: bool = True,
) -> Dict[str, Any]:
    """Execute the 4-agent GTM pipeline end-to-end."""
    firms = ICPProspectingAgent().load_targets(targets_file)
    proof = ProofAssetAgent().generate_proof()
    if not proof.get("audit_passed"):
        return {
            "firms_count": len(firms),
            "proof": proof,
            "queue_path": str(queue_out_path),
            "dispatch": {
                "smtp_configured": False,
                "dry_run": True,
                "total_messages": 0,
                "sent": 0,
                "dry_run_queued": 0,
                "skipped": len(firms),
                "aborted_reason": "proof_failed",
            },
        }
    messages = OutreachComposerAgent().compose(firms, proof, app_url=app_url or public_app_url())

    queue_out_path.parent.mkdir(parents=True, exist_ok=True)
    queue_out_path.write_text(
        json.dumps({"proof": proof, "messages": messages}, indent=2),
        encoding="utf-8",
    )

    dispatch_summary = DispatchAgent(
        sent_log_path=sent_log_path,
        suppression_path=suppression_path,
    ).dispatch(messages, dry_run=dry_run, suppressed_emails=suppressed_emails)
    return {
        "firms_count": len(firms),
        "proof": proof,
        "queue_path": str(queue_out_path),
        "dispatch": dispatch_summary,
    }
