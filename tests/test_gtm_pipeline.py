"""Tests for the 4-agent autonomous GTM pipeline."""
from __future__ import annotations

import json
from pathlib import Path

from src.gtm.gtm_agents import (
    DispatchAgent,
    ICPProspectingAgent,
    OutreachComposerAgent,
    ProofAssetAgent,
    run_gtm_pipeline,
)


def test_gtm_4_agent_pipeline_dry_run_and_idempotent_dispatch(tmp_path: Path, monkeypatch):
    firms = ICPProspectingAgent().load_targets()
    assert len(firms) == 5

    proof = ProofAssetAgent().generate_proof()
    assert proof["audit_passed"] is True
    assert proof["max_discrepancy"] == "0.000000e+00"

    messages = OutreachComposerAgent().compose(firms, proof, "https://valucore.onrender.com")
    assert len(messages) == 5
    assert "largest difference 0.00" in messages[0]["body"]

    # Test with explicit contact_email + mocked SMTP send_email
    targets_file = tmp_path / "targets.json"
    targets_file.write_text(
        json.dumps([
            {
                "firm_id": "transique",
                "name": "Transique Corporate Advisors",
                "website": "https://transiqueadvisors.com",
                "segment": "IBBI Valuer",
                "decision_maker_title": "Managing Partner",
                "contact_email": "partner@example.com",
                "pain_angle": "Ind AS DCF",
            }
        ]),
        encoding="utf-8",
    )
    queue_path = tmp_path / "queue.json"
    sent_log = tmp_path / "sent.json"

    sent_calls = []
    monkeypatch.setattr("src.portal.mailer.email_delivery_configured", lambda: True)
    monkeypatch.setattr("src.portal.mailer.send_email", lambda to, subj, body: sent_calls.append((to, subj)))

    # First live run sends 1 email
    res1 = run_gtm_pipeline(
        targets_file=targets_file,
        queue_out_path=queue_path,
        sent_log_path=sent_log,
        dry_run=False,
    )
    assert res1["dispatch"]["sent"] == 1
    assert len(sent_calls) == 1

    # Second run is idempotent (skips already-sent firm)
    res2 = run_gtm_pipeline(
        targets_file=targets_file,
        queue_out_path=queue_path,
        sent_log_path=sent_log,
        dry_run=False,
    )
    assert res2["dispatch"]["sent"] == 0
    assert res2["dispatch"]["skipped"] == 1
    assert len(sent_calls) == 1


def test_gtm_pipeline_fails_closed_when_proof_fails(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(
        ProofAssetAgent,
        "generate_proof",
        lambda self: {"audit_passed": False, "gates_passed": 0, "gates_total": 6, "max_discrepancy": "error"},
    )
    res = run_gtm_pipeline(queue_out_path=tmp_path / "q.json", dry_run=False)
    assert res["dispatch"]["sent"] == 0
    assert res["dispatch"]["aborted_reason"] == "proof_failed"


def test_gtm_dispatch_respects_kill_switch_and_suppression(tmp_path: Path, monkeypatch):
    monkeypatch.setattr("src.portal.mailer.email_delivery_configured", lambda: True)
    monkeypatch.setenv("GTM_KILL_SWITCH", "1")

    res_ks = DispatchAgent(sent_log_path=tmp_path / "sent.json").dispatch(
        [{"firm_id": "f1", "to_email": "a@example.com", "subject": "s", "body": "b"}],
        dry_run=False,
    )
    assert res_ks["sent"] == 0
    assert res_ks["aborted_reason"] == "kill_switch_active"

    monkeypatch.delenv("GTM_KILL_SWITCH", raising=False)
    sent = []
    monkeypatch.setattr("src.portal.mailer.send_email", lambda to, subj, body: sent.append(to))
    res_sup = DispatchAgent(sent_log_path=tmp_path / "sent2.json").dispatch(
        [{"firm_id": "f1", "to_email": "optout@example.com", "subject": "s", "body": "b"}],
        dry_run=False,
        suppressed_emails={"optout@example.com"},
    )
    assert res_sup["sent"] == 0
    assert res_sup["skipped"] == 1
    assert len(sent) == 0


def test_gtm_dispatch_aborts_when_smtp_not_configured(tmp_path: Path, monkeypatch):
    monkeypatch.setattr("src.portal.mailer.email_delivery_configured", lambda: False)
    monkeypatch.delenv("GTM_KILL_SWITCH", raising=False)

    res = DispatchAgent(sent_log_path=tmp_path / "sent_unconfigured.json").dispatch(
        [{"firm_id": "f1", "to_email": "a@example.com", "subject": "s", "body": "b"}],
        dry_run=False,
    )
    assert res["sent"] == 0
    assert res["aborted_reason"] == "smtp_not_configured"


def test_gtm_dispatch_respects_max_per_run_dedupes_email_and_fails_closed(tmp_path: Path, monkeypatch):
    import pytest

    monkeypatch.setattr("src.portal.mailer.email_delivery_configured", lambda: True)
    monkeypatch.delenv("GTM_KILL_SWITCH", raising=False)
    sent = []
    monkeypatch.setattr("src.portal.mailer.send_email", lambda to, subj, body: sent.append(to))

    log_path = tmp_path / "sent_cap.json"
    msgs = [
        {"firm_id": "f1", "to_email": "Partner <dup@example.com>", "subject": "Hello 1", "body": "Body 1"},
        {"firm_id": "f2", "to_email": "DUP@example.com", "subject": "Hello 2", "body": "Body 2"},
        {"firm_id": "f3", "to_email": "third@example.com", "subject": "Hello 3", "body": "Body 3"},
    ]
    res = DispatchAgent(sent_log_path=log_path).dispatch(msgs, dry_run=False, max_per_run=1)
    assert res["sent"] == 1
    assert res["aborted_reason"] == "rate_limit_reached"
    assert sent == ["dup@example.com"]

    # Second run skips duplicate email under f2 and sends f3
    res2 = DispatchAgent(sent_log_path=log_path).dispatch(msgs, dry_run=False, max_per_run=5)
    assert res2["sent"] == 1
    assert sent == ["dup@example.com", "third@example.com"]

    # Corrupt sent log must fail closed instead of re-sending
    bad_log = tmp_path / "corrupt_sent.json"
    bad_log.write_text("{corrupt json", encoding="utf-8")
    with pytest.raises(Exception):
        DispatchAgent(sent_log_path=bad_log).dispatch(msgs, dry_run=False)


def test_gtm_persistent_suppression_file_and_domain_optout(tmp_path: Path, monkeypatch):
    import json

    monkeypatch.setattr("src.portal.mailer.email_delivery_configured", lambda: True)
    monkeypatch.delenv("GTM_KILL_SWITCH", raising=False)
    sent = []
    monkeypatch.setattr("src.portal.mailer.send_email", lambda to, subj, body: sent.append(to))

    supp_path = tmp_path / "suppression.json"
    supp_path.write_text(
        json.dumps({"emails": ["blocked@ok.com"], "domains": ["optout-firm.com"]}),
        encoding="utf-8",
    )
    msgs = [
        {"firm_id": "f1", "to_email": "blocked@ok.com", "subject": "S1", "body": "B1"},
        {"firm_id": "f2", "to_email": "ceo@optout-firm.com", "subject": "S2", "body": "B2"},
        {"firm_id": "f3", "to_email": "allowed@ok.com", "subject": "S3", "body": "B3"},
    ]
    res = DispatchAgent(sent_log_path=tmp_path / "sent_s.json", suppression_path=supp_path).dispatch(
        msgs, dry_run=False
    )
    assert res["sent"] == 1
    assert res["skipped"] == 2
    assert sent == ["allowed@ok.com"]

