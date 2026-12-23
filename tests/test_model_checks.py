"""A pass or a fail in a report, on the page or in an email is the result of a check that really ran."""
from __future__ import annotations

import io
import json
import re
import shutil
import subprocess
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import openpyxl
import pytest
from docx import Document
from pptx import Presentation

from financial_engine.audit.provenance import build_provenance_ledger
from financial_engine.core.accounting import AccountingVerifier
from financial_engine.core.config import ModelConfiguration
from financial_engine.engine import FinancialEngine
from financial_engine.excel.builder import InstitutionalExcelBuilder
from financial_engine.reporting.executive_memo import ExecutiveMemoGenerator
from financial_engine.reporting.html_dashboard import HTMLDashboardGenerator
from financial_engine.valuation.bank_model import build_bank_config
from src.erp.tally_adapter import TallyAdapter
from src.engine.balance_check import check_record, largest_balance_difference
from src.exporters.model_checks import checks_line, model_checks
from src.portal import database
from src.portal.database import AuditLedgerEntry, ERPConnection, ReportFingerprint, encrypt_token
from src.portal.word_report import build_word_report
from src.workers import erp_sync_tasks as erp
from tests.excel_eval import Recalculated
from tests.test_audit_wording import sample_demo
from tests.test_bank_valuation import _company as bank_company
from tests.test_company_workbooks import _config
from tests.test_rate_sources import _job_result
from tests.test_upload_results import _accounts, _upload
from tests.wording import pack_texts, page_text, slide_text

ROOT = Path(__file__).resolve().parent.parent
BALANCE, FORMULAS = "Balance sheet balances in every year", "Excel formulas scanned for errors"
EQUITY = "Equity grows by profit less payouts in every forecast year"
PASSED = "Model checks passed: balance sheet balances in every year (largest difference 0.00), no Excel formula errors"
OUT_BY_25 = ("Model checks need review: balance sheet does not balance in every year (largest difference 25.00), "
             "no Excel formula errors")


def _out_of_balance(lines: dict, year: int) -> dict:
    """The same accounts with 25 more owed by customers in one reported year, and nothing to match it."""
    receivables = list(lines["receivables"])
    receivables[year] += 25.0
    return {**lines, "receivables": receivables}


# ── What the checks say ──────────────────────────────────────────────────────

@pytest.mark.parametrize("meta, results, line", [
    ({"max_discrepancy": 0.0, "formula_scan_clean": True},
     [("✔", "Passed (largest difference 0.00)"), ("✔", "Passed")], PASSED),
    ({"max_discrepancy": 25.0, "formula_scan_clean": True},
     [("✘", "Failed (largest difference 25.00)"), ("✔", "Passed")], OUT_BY_25),
    ({"max_discrepancy": 0.0, "formula_scan_clean": False},
     [("✔", "Passed (largest difference 0.00)"), ("✘", "Failed")],
     "Model checks need review: balance sheet balances in every year (largest difference 0.00), Excel formula errors found"),
    ({"max_discrepancy": 0.004, "formula_scan_clean": True},  # never "failed, difference 0.00"
     [("✘", "Failed (largest difference 0.0040)"), ("✔", "Passed")],
     "Model checks need review: balance sheet does not balance in every year (largest difference 0.0040), no Excel formula errors"),
    ({}, [("–", "Not run"), ("–", "Not run")],
     "Model checks need review: balance sheet not checked, Excel formulas not checked"),
])
def test_each_check_is_reported_as_it_came_out(meta, results, line):
    checks = model_checks(meta)
    assert [check.name for check in checks] == [BALANCE, FORMULAS]
    assert [(check.mark, check.result) for check in checks] == results
    assert checks_line(meta, all(check.passed for check in checks)) == line


def test_nothing_to_compare_is_not_a_pass():
    checked = AccountingVerifier().verify_all({})
    assert not checked.is_valid and checked.overall_status != "PASSED"
    assert [(check.passed, check.details) for check in checked.checks] == [(False, "Not checked: nothing to compare")] * 6
    assert largest_balance_difference({"periods": ["FY24A"], "cash": [5.0]}, None) is None
    record = check_record(None)
    assert not record["all_passed"] and record["overall_status"] == "NOT_RUN" and record["checks"][0]["passed"] is None


def test_every_year_is_checked_and_a_blank_counts_as_nothing():
    """As in the workbook, whose balance check row covers the reported years too."""
    forecast = SimpleNamespace(bs_total_assets=[100.0, 110.0], bs_total_liab_equity=[100.0, 110.0])
    years = {"periods": ["FY23A", "FY24A", "FY25A"], "cash": [60.0, 70.0, 90.0], "share_capital": [60.0, 70.0, 90.0]}
    assert largest_balance_difference(years, forecast) == 0.0
    assert largest_balance_difference({**years, "debt": [None, 2.5, None]}, forecast) == 2.5
    assert largest_balance_difference(years, SimpleNamespace(bs_total_assets=[100.0], bs_total_liab_equity=[96.0])) == 4.0


def test_a_record_made_without_results_does_not_say_the_checks_passed():
    record = build_provenance_ledger(job_id="J", raw_input="x", coa_mapping={}, model_data={"revenue": 1.0})
    assert record.invariant_status == {"all_passed": False, "overall_status": "NOT_RUN", "max_discrepancy": None}
    assert record.verify_integrity()["verified"] is False


# ── The reports ──────────────────────────────────────────────────────────────

@pytest.fixture(scope="module", params=[False, True], ids=["balanced", "out of balance"])
def report(request, tmp_path_factory):
    """An uploaded company's report pack, with whether its accounts are out of balance."""
    accounts = _out_of_balance(_accounts(), 0) if request.param else _accounts()
    result = _upload(tmp_path_factory.mktemp("pack"), accounts)
    return {"files": result["_private_files"], "failed": request.param, "result": result}


def test_the_pdf_heads_the_page_with_what_was_found(report):
    text = re.sub(r"\s+", " ", pack_texts(report["files"])["pdf_tearsheet"])
    expected, other = (OUT_BY_25, "Model checks passed") if report["failed"] else (PASSED, "need review")
    assert expected in text and other not in text


def test_the_website_and_the_word_report_agree_with_the_files(report):
    checked = report["result"]["accounting_audit"]
    assert checked["is_valid"] is (not report["failed"])
    assert checked["max_discrepancy"] == pytest.approx(25.0 if report["failed"] else 0.0, abs=1e-6)
    cells = " | ".join(cell.text for table in Document(io.BytesIO(build_word_report(report["result"]))).tables
                       for row in table.rows for cell in row.cells)
    expected = "Failed (largest difference 25.00)" if report["failed"] else "Passed (largest difference 0.00)"
    assert f"{BALANCE} | {expected}" in cells


def test_the_word_report_does_not_print_a_failed_gap_as_zero(report):
    found = {**report["result"]["accounting_audit"], "is_valid": False, "max_discrepancy": 0.002}
    word = Document(io.BytesIO(build_word_report({**report["result"], "accounting_audit": found})))
    rows = {row.cells[0].text: row.cells[1].text for table in word.tables for row in table.rows}
    assert (rows["Accounting checks"], rows["Largest difference"]) == ("Need review", "0.0020")


def test_the_slides_tick_only_what_passed(report):
    slides = [slide_text(slide) for slide in Presentation(report["files"]["pptx_pitchbook"]).slides]
    assert ("Model checks need review" if report["failed"] else "Model checks passed") in slides[0]
    checks = next(text for text in slides if "\nModel checks\n" in text)
    balance = "✘ Balance sheet balances in every year: Failed (largest difference 25.00)" if report["failed"] \
        else "✔ Balance sheet balances in every year: Passed (largest difference 0.00)"
    assert balance in checks and "✔ Excel formulas scanned for errors: Passed" in checks
    assert checks.count("✔") == (1 if report["failed"] else 2)
    assert "This is not an audit" in checks and "cash" not in checks.lower()


def test_the_slide_gives_the_time_of_the_check_in_utc(report):
    checks = next(text for slide in Presentation(report["files"]["pptx_pitchbook"]).slides
                  if "\nModel checks\n" in (text := slide_text(slide)))
    shown = datetime.strptime(re.search(r"(\d{4}-\d\d-\d\d \d\d:\d\d) UTC", checks).group(1), "%Y-%m-%d %H:%M")
    assert abs(datetime.now(timezone.utc) - shown.replace(tzinfo=timezone.utc)) < timedelta(minutes=15)


def test_the_workbook_gives_the_real_balance_check(report):
    book = openpyxl.load_workbook(report["files"]["xlsx_model"])
    trail = book["09_Audit_Trail"]
    row = next(row for row in trail.iter_rows(min_row=1, max_row=12, values_only=True) if row[0] == BALANCE)
    expected = "Failed (largest difference 25.00)" if report["failed"] else "Passed (largest difference 0.00)"
    assert row[1] == expected
    assert book.properties.keywords.split(";")[1:] == [f"BalanceCheck:{expected.split(' ')[0]}"]


def test_a_workbook_made_without_a_check_says_so():
    from src.exporters.tabs.tab_09_audit_ledger import build_audit_ledger

    book = openpyxl.Workbook()
    build_audit_ledger(book, {"Base": {"dcf": {"enterprise_value": 10.0}}}, metadata={"name": "Acme"})
    assert "Not run" in [row[1] for row in book["09_Audit_Trail"].iter_rows(max_row=12, values_only=True)]
    assert book.properties.keywords.endswith("BalanceCheck:Not run")


# ── The valuation engine's own reports ───────────────────────────────────────

@pytest.fixture(scope="module", params=[(0.0, "0.00"), (0.002, "0.0020"), (25.0, "25.00")],
                ids=["balanced", "out by a rounding", "out of balance"])
def engine_model(request):
    """A solved company with this much share capital that no asset matches in every year, and how a report prints it."""
    gap, printed = request.param
    config = _config()
    config.historicals.share_capital = [value + gap for value in config.historicals.share_capital]
    return {"model": FinancialEngine(config).solve(mc_iterations=50), "failed": gap > 0, "difference": printed}


def test_the_dashboard_shows_the_checks_it_ran(engine_model):
    page = HTMLDashboardGenerator(engine_model["model"]).render()
    text = page_text(page)
    assert ("Accounting checks need review" if engine_model["failed"] else "Accounting checks passed") in text
    assert re.search(r"Largest balance difference[\s|]+(\d+\.\d+)", text).group(1) == engine_model["difference"]
    assert ('<span class="fail-tag">✗ FAILED' in page) is engine_model["failed"]


def test_the_memo_counts_the_checks_that_passed(engine_model):
    memo = ExecutiveMemoGenerator(engine_model["model"]).render()
    passed = 5 if engine_model["failed"] else 6
    assert f"{passed} of 6 passed (largest difference {engine_model['difference']})" in memo and "not an audit" in memo


def test_the_engine_workbook_sees_a_gap_that_is_the_same_every_year(tmp_path, engine_model):
    path = InstitutionalExcelBuilder(model=engine_model["model"]).build_workbook(str(tmp_path / "engine.xlsx"))
    book = Recalculated(path)
    assert book.value("Checks", "C5") == ("ERROR" if engine_model["failed"] else "OK")
    outcome = "Need review" if engine_model["failed"] else "Passed"
    assert book.value("09_Audit_Trail", "C9") == f"{outcome} (largest difference {engine_model['difference']})"


def test_the_page_shows_the_review_printed_in_the_report(tmp_path):
    """The page once called a terminal value normal that the report flagged."""
    result = _job_result(tmp_path, ticker="NVDA")
    memo = Path(result["_private_files"]["investment_memo_md"]).read_text(encoding="utf-8")
    flagged = [item["title"] for item in result["quant_review"]["anomalies"]]
    assert flagged and flagged == re.findall(r"\*\*\[\w+\] (.+?) \(", memo)


# ── Packs built from an accounting system ────────────────────────────────────

@pytest.fixture(params=[False, True], ids=["balanced", "out of balance"])
def ledger_out_of_balance(request, monkeypatch):
    """Whether the ledger the accounting system hands over is out of balance."""
    if request.param:
        real = TallyAdapter.normalize_to_engine_payload

        def shifted(self, *args, **kwargs):
            payload = real(self, *args, **kwargs)
            return {**payload, "historicals": _out_of_balance(payload["historicals"], -1)}

        monkeypatch.setattr(TallyAdapter, "normalize_to_engine_payload", shifted)
    return request.param


def test_the_sample_pack_reports_the_check_it_ran(tmp_path, ledger_out_of_balance):
    result = sample_demo(tmp_path)
    audit = result["accounting_audit"]
    assert [check["name"] for check in audit["checks"]] == ["Balance Sheet Identity (Assets = Liabilities + Equity)"]
    assert audit["is_valid"] is audit["checks"][0]["passed"] is (not ledger_out_of_balance)
    assert audit["max_discrepancy"] == pytest.approx(25.0 if ledger_out_of_balance else 0.0, abs=1e-6)
    assert (OUT_BY_25 if ledger_out_of_balance else PASSED) in re.sub(r"\s+", " ", pack_texts(result["_private_files"])["pdf_tearsheet"])
    with database.SessionLocal() as db:
        root = result["merkle_root_sha256"]
        recorded = json.loads(db.query(AuditLedgerEntry).filter_by(merkle_root_sha256=root).one().lineage_manifest_json)
        assert recorded["invariant_status"]["all_passed"] is (not ledger_out_of_balance)
        files = db.query(ReportFingerprint).filter_by(certificate_id=root).all()
        assert files and {row.checks_passed for row in files} == {not ledger_out_of_balance}


def test_a_synced_pack_is_emailed_with_the_result_of_its_check(tmp_path, monkeypatch, ledger_out_of_balance):
    sent: list[dict] = []
    monkeypatch.setattr(TallyAdapter, "reads_ledger", True)
    monkeypatch.setattr(erp, "board_pack_recipient", lambda session, tenant_id: "cfo@example.com")
    monkeypatch.setattr(erp, "send_monthly_board_pack_email", lambda **kwargs: sent.append(kwargs))
    database.init_database()
    with database.SessionLocal() as db:
        connection = ERPConnection(tenant_id=uuid.uuid4().hex, provider="tally", org_name="Acme Ltd",
                                   encrypted_access_token=encrypt_token("token"), status="connected")
        db.add(connection)
        db.commit()
        connection_id = connection.id
    result = erp.execute_erp_connection_sync(connection_id, output_root=tmp_path)
    assert result["invariants_passed"] is (not ledger_out_of_balance)
    assert [email["checks"] for email in sent] == [OUT_BY_25 if ledger_out_of_balance else PASSED]


# ── The page ─────────────────────────────────────────────────────────────────

def _window(status: dict, answer: dict, review: dict | None = None) -> dict[str, str]:
    run = subprocess.run([shutil.which("node"), str(ROOT / "tests" / "js" / "check_results.mjs"),
                          json.dumps({"merkle_root_sha256": "ab" * 32, "invariant_status": status}), json.dumps(answer),
                          json.dumps(review)],
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_the_checks_window_shows_only_recorded_results():
    nothing = _window({}, {"verified": False})["checks"]
    assert "No check results were recorded" in nothing and "Passed" not in nothing and "✓" not in nothing
    failed = _window({"checks": [{"name": "Balance", "passed": False, "max_discrepancy": 25.0}]}, {"verified": False})["checks"]
    assert "Failed" in failed and "25" in failed and "Passed" not in failed
    unknown = _window({"checks": [{"name": "Balance", "passed": None, "max_discrepancy": None}]}, {"verified": False})["checks"]
    assert "Not run" in unknown and "Passed" not in unknown


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_looking_up_a_fingerprint_says_what_was_found():
    job = {"job_id": "job-1", "merkle_root_sha256": "ab" * 32}
    good = _window({}, {"verified": True, "invariant_status": {"all_passed": True}, **job})["lookup"]
    failed = _window({}, {"verified": False, "invariant_status": {"all_passed": False}, **job})["lookup"]
    missing = _window({}, {"verified": False, "message": "No record has this fingerprint."})["lookup"]
    assert "Record found" in good and "checks passed" in good
    assert "Record found" in failed and "did not all pass" in failed and "checks passed" not in failed
    assert "No record has this fingerprint" in missing and "Record found" not in missing


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_a_clean_review_names_no_check_that_was_not_made():
    summary = "None of the bank checks raised a point."
    shown = _window({}, {"verified": False}, {"status": "clean", "anomalies": [], "summary": summary})["review"]
    assert summary in shown and "Working Capital" not in shown and "passed" not in shown


# ── Banks ────────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def bank(tmp_path_factory) -> dict:
    return _job_result(tmp_path_factory.mktemp("bank"), entity_id="US:JPM")


def test_a_bank_report_names_only_the_check_made_on_a_bank(bank):
    """Its loans, deposits and cash are not modelled, so no report may say they were checked."""
    assert [check["name"] for check in bank["accounting_audit"]["checks"]] == [EQUITY]
    word = Document(io.BytesIO(build_word_report(bank)))
    texts = {**pack_texts(bank["_private_files"]),
             "word": " | ".join(cell.text for table in word.tables for row in table.rows for cell in row.cells)}
    for name, text in texts.items():
        assert not re.search(r"balance check|balance sheet balances|largest balance|roll-forward|working capital change", text, re.I), name
    assert f"{EQUITY}: Passed (largest difference 0.00)" in texts["pptx_pitchbook"]
    assert f"{EQUITY} | Passed (largest difference 0.00)" in texts["word"]
    for name in ("pdf_tearsheet", "investment_memo_md", "dashboard_html"):
        assert EQUITY.lower() in re.sub(r"\s+", " ", texts[name]).lower(), name


def test_the_bank_workbook_sees_gaps_that_cancel_each_other_out(bank):
    """One year 5 too high and the next 5 too low once added up to no difference."""
    path = bank["_private_files"]["xlsx_model"]
    paid_out = {("Valuation", "B9"): "=B7-B8+5", ("Valuation", "C9"): "=C7-C8-5"}
    assert Recalculated(path).value("Summary", "B13") == pytest.approx(0.0)
    assert Recalculated(path, paid_out).value("Summary", "B13") == pytest.approx(5.0)


def test_a_bank_forecast_that_pays_out_more_than_it_earns_fails_the_check():
    settings = build_bank_config(bank_company(), 0.042, 0.048, 0.025)
    settings["assumptions"]["dividend_payout"] = [share + 0.1 for share in settings["assumptions"]["dividend_payout"]]
    model = FinancialEngine(ModelConfiguration.from_dict(json.loads(json.dumps(settings)))).solve(run_mc=False, run_scenarios=False)
    check, = model.audit_certificate.checks
    assert (check.name, check.passed, model.audit_certificate.is_valid) == (EQUITY, False, False)
    assert check.max_discrepancy == pytest.approx(0.1 * sum(model.income_statement.pat[-5:]))
