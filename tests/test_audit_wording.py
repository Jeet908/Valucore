"""No report, page, email or document may claim an audit, a certification or a check that nobody did.

The software checks its own arithmetic. No auditor looks at the figures, and a valuer signs these reports.
"""
from __future__ import annotations

import io
import json
import re
import uuid
from pathlib import Path

import pytest
from docx import Document

from src.exporters.audit_annexure import SCOPE_NOTE
from src.portal import database
from src.portal.database import Job, init_database
from src.portal.word_report import build_word_report
from src.workers.erp_sync_tasks import execute_erp_sample_demo
from tests.test_rate_sources import _job_result
from tests.test_upload_results import _accounts, _upload
from tests.wording import CLAIMS, IN_A_REPORT, RESULTS_TYPED_IN, file_text, found, pack_texts, page_text

ROOT = Path(__file__).resolve().parent.parent
NOT_SHOWN = ("scratch", "observability", "__pycache__")  # developer files and the server's own log
SOURCES = sorted(path for folder in ("src", "financial_engine") for path in (ROOT / folder).rglob("*")
                 if path.suffix in (".py", ".js", ".html") and not set(NOT_SHOWN) & set(path.parts))
SOURCES += [ROOT / "app.py", ROOT / "discover_and_run.py", ROOT / "scripts" / "fetch_and_prepare_data.py"]
DOCUMENTS = [ROOT / name for name in ("README.md", "SKILL.md", "docs/ARCHITECTURE.md", "docs/METHODOLOGY.md",
                                      "docs/SAAS_LAUNCH.md", "docs/USER_GUIDE.md", "benchmarks/BENCHMARK_REPORT.md",
                                      "benchmarks/run_benchmark.py")]
PORTAL = ROOT / "src" / "portal"


def _in_files(pattern: re.Pattern[str], paths: list[Path]) -> dict[str, list[str]]:
    hits = {path.relative_to(ROOT).as_posix(): found(pattern, file_text(path)) for path in paths}
    return {name: words for name, words in hits.items() if words}


def sample_demo(tmp_path: Path) -> dict:
    """The pack the website builds from sample figures of an accounting system."""
    init_database()
    tenant_id, job_id = f"tenant-demo-{uuid.uuid4()}", str(uuid.uuid4())
    with database.SessionLocal() as db:
        db.add(database.User(id=tenant_id, email=f"{tenant_id}@example.com", org_id=tenant_id))
        db.commit()
        db.add(Job(id=job_id, user_id=tenant_id, tenant_id=tenant_id, kind="erp_sync", status="pending",
                   workspace_path=str(tmp_path), input_name="tally_demo"))
        db.commit()
    return execute_erp_sample_demo("tally", job_id, tenant_id, tmp_path)


PACKS = {
    "listed company": lambda tmp_path: _job_result(tmp_path, ticker="NVDA"),
    "bank": lambda tmp_path: _job_result(tmp_path, entity_id="US:JPM"),
    "partnership": lambda tmp_path: _job_result(tmp_path, entity_id="ADV:DELOITTE"),
    "upload": lambda tmp_path: _upload(tmp_path, _accounts()),
    "accounting system sample": sample_demo,
}


@pytest.mark.parametrize("kind", PACKS)
def test_no_report_claims_an_audit(tmp_path, kind):
    result = PACKS[kind](tmp_path)
    word = Document(io.BytesIO(build_word_report(result)))
    cells = (cell.text for table in word.tables for row in table.rows for cell in row.cells)
    texts = {**pack_texts(result["_private_files"]), "word": " ".join([*(p.text for p in word.paragraphs), *cells])}
    assert {"pdf_tearsheet", "pptx_pitchbook", "xlsx_model"} <= set(texts)
    claims = {name: found(IN_A_REPORT, text) for name, text in texts.items()}
    assert {name: words for name, words in claims.items() if words} == {}


def test_no_page_email_or_message_claims_an_audit():
    assert _in_files(CLAIMS, SOURCES) == {}


def test_no_text_gives_the_result_of_a_check_before_it_has_run():
    assert _in_files(RESULTS_TYPED_IN, SOURCES) == {}


def test_no_document_claims_an_audit():
    assert _in_files(CLAIMS, DOCUMENTS) == {}


def test_the_certificate_says_it_is_not_an_audit():
    pages = [page_text((PORTAL / name).read_text(encoding="utf-8")) for name in ("landing.html", "pricing.html")]
    for text in (SCOPE_NOTE, *pages, file_text(PORTAL / "static" / "verify.js")):
        assert "not an audit" in text


def test_the_results_page_shows_no_pass_before_a_run():
    page = page_text((PORTAL / "index.html").read_text(encoding="utf-8"))
    assert re.findall(r"\bPASS(?:ED)?\b|\bVerified\b", page) == []


def test_the_home_page_does_not_say_an_unbalanced_model_is_held_back():
    """It is issued with a warning, so the page may not promise otherwise."""
    page = page_text((PORTAL / "landing.html").read_text(encoding="utf-8"))
    assert "ship" not in page and "the report says so" in page


def test_a_board_pack_email_says_what_was_checked(monkeypatch):
    from src.portal import mailer

    sent: list[str] = []
    monkeypatch.setattr(mailer, "email_delivery_configured", lambda: True)
    monkeypatch.setattr(mailer, "send_email", lambda recipient, subject, body: sent.append(f"{subject}\n{body}"))
    checks = "Model checks need review: balance sheet does not balance in every year (largest difference 25.00)"
    assert mailer.send_monthly_board_pack_email("cfo@example.com", "Acme Ltd", None, {}, checks=checks)
    text = json.dumps(sent)
    assert "Acme Ltd" in text and checks in text and "not an audit" in text
    assert found(IN_A_REPORT, text) == [] and found(RESULTS_TYPED_IN, text) == []
