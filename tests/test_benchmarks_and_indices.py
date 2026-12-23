"""
Open accounting benchmark, retired sector indices, and the daily preview shown on the app page.
"""
from __future__ import annotations

import re

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import app
from benchmarks.run_benchmark import run_benchmark
from financial_engine.core.config import ModelConfiguration
from financial_engine.engine import FinancialEngine
from financial_engine.simulation.scenarios import create_scenario_configurations
from src.portal.daily_preview import preview_payload

ROOT = Path(__file__).resolve().parent.parent


def test_accounting_benchmark_runner_and_reports():
    """
    The benchmark passes all six accounting checks for each sample company, and reports only what it measured.
    """
    results = run_benchmark()
    assert results is not None
    assert "summary" in results
    assert "regimes" in results

    summary = results["summary"]
    det = summary["deterministic_engine"]

    # 1. Zero Balance Sheet Discrepancy Assertion
    assert det["max_balance_sheet_error"] == 0.0, f"Engine produced non-zero BS error: {det['max_balance_sheet_error']}"
    assert det["accounting_invariant_pass_rate_pct"] == 100.0
    assert (det["invariants_passed"], det["total_invariants"]) == (18, 18)
    assert not {"excel_formula_errors", "sha256_lineage_coverage_pct"} & set(det)

    # 2. Verify all 3 global regimes are represented
    regime_ids = [r["regime_id"] for r in results["regimes"]]
    assert "ind_as_schedule_iii" in regime_ids
    assert "us_gaap_saas" in regime_ids
    assert "uk_eu_ifrs" in regime_ids

    for r in results["regimes"]:
        r_det = r["deterministic_engine"]
        assert r_det["max_balance_sheet_error"] == 0.0
        assert r_det["invariants_passed"] == 6
        assert r_det["invariant_pass_rate_pct"] == 100.0
        assert r_det["audit_certificate_status"] == "PASSED"

    # 3. Verify physical files were generated
    from benchmarks.run_benchmark import JSON_FILE as json_file, REPORT_FILE as report_file

    assert report_file.exists(), "BENCHMARK_REPORT.md was not generated"
    assert json_file.exists(), "benchmark_results.json was not generated"

    report_text = report_file.read_text(encoding="utf-8")
    assert "0.000000e+00" in report_text
    assert "18 of 18 accounting checks passed" in report_text and "no LLM was run" in report_text
    assert "Balance Sheet Max Discrepancy" in report_text
    assert "India Ind AS / Schedule III" in report_text
    assert "US GAAP" in report_text
    assert "UK / EU IFRS" in report_text

    raw_json = json.loads(json_file.read_text(encoding="utf-8"))
    assert raw_json["summary"]["deterministic_engine"]["max_balance_sheet_error"] == 0.0


def test_no_typed_in_sector_figures_are_published():
    """The sector indices were typed in, not calculated, so nothing may serve or publish them."""
    client = TestClient(app)
    assert client.get("/api/v1/public/indices").status_code == 404
    assert client.get("/api/v1/public/indices/global-saas-roic").status_code == 404

    sources = [ROOT / "app.py", *(ROOT / "src").rglob("*.py"), *(ROOT / "src" / "portal").rglob("*.html")]
    for claim in ("fair_value_dcf", "Live Regulatory Feed", "calculated programmatically from live regulatory filings"):
        assert not [path.name for path in sources if claim in path.read_text(encoding="utf-8", errors="ignore")]


def test_each_preview_card_shows_what_its_own_scenario_gave():
    base = ModelConfiguration()
    model = FinancialEngine(base).solve(run_mc=False, run_scenarios=True)
    payload = preview_payload(model, {"ticker": "TEST"}, "2026-12-23")
    for kind, config in create_scenario_configurations(base).items():
        card = payload[kind.name.lower()]
        alone = FinancialEngine(config).solve(run_mc=False, run_scenarios=False)
        years = len(config.assumptions.revenue_growth)
        revenue = alone.income_statement.revenue
        assert card["price"] == round(alone.value_per_share, 2)
        assert card["wacc_pct"] == round(alone.wacc * 100, 1)
        assert card["rev_growth_pct"] == round(((revenue[-1] / revenue[-1 - years]) ** (1 / years) - 1) * 100, 1)
        assert card["ebitda_margin_pct"] == round(alone.income_statement.ebitda[-1] / revenue[-1] * 100, 1)
        assert card["vs_base_pct"] == pytest.approx((alone.value_per_share / model.value_per_share - 1) * 100, abs=0.06)


def test_old_index_pages_redirect_to_the_app():
    client = TestClient(app)

    # 1. GET /indices cleanly redirects to /
    hub_resp = client.get("/indices", follow_redirects=False)
    assert hub_resp.status_code == 307
    assert hub_resp.headers["location"] == "/app"

    # 2. GET /indices/{sector_slug} cleanly redirects to /
    detail_resp = client.get("/indices/indian-defence-it", follow_redirects=False)
    assert detail_resp.status_code == 307
    assert detail_resp.headers["location"] == "/app"

    # 3. GET /benchmarks cleanly redirects to /
    bench_resp = client.get("/benchmarks", follow_redirects=False)
    assert bench_resp.status_code == 307
    assert bench_resp.headers["location"] == "/app"

    # 4. GET /embed/indices WordPress Embed Snippet cleanly redirects to /
    embed_resp = client.get("/embed/indices", follow_redirects=False)
    assert embed_resp.status_code == 307
    assert embed_resp.headers["location"] == "/app"

    # 5. Following redirect to / loads the commercial portal with the Enterprise Audit Guarantee badge
    portal_resp = client.get("/indices", follow_redirects=True)
    assert portal_resp.status_code == 200
    assert "Value any company in under a minute." in re.sub(r"<[^>]+>", "", portal_resp.text)
    assert "ValuCore" in portal_resp.text


def test_private_api_gives_no_cross_site_access():
    response = TestClient(app).post("/api/v1/model/live-scrape", headers={"Origin": "https://valucore.onrender.com"})
    assert "access-control-allow-origin" not in response.headers


def test_guest_live_valuation_end_to_end():
    """
    Verify full guest live valuation lifecycle:
    1. Unauthenticated POST /api/v1/model/live-scrape succeeds with HTTP 202 and issues guest session.
    2. Polling GET /api/v1/jobs/{job_id} succeeds for guest without 401.
    3. Downloading deliverable files via GET /api/v1/jobs/{job_id}/files/{file_key} returns 200.
    """
    from src.portal.database import init_database
    init_database()
    client = TestClient(app)

    # 1. Trigger live scrape for domain as anonymous guest
    resp = client.post(
        "/api/v1/model/live-scrape",
        json={"ticker": "NVDA"},
    )
    assert resp.status_code == 202, f"Expected 202, got {resp.status_code}: {resp.text}"
    body = resp.json()
    assert "job_id" in body
    job_id = body["job_id"]

    # 2. Poll job status
    poll_resp = client.get(f"/api/v1/jobs/{job_id}")
    assert poll_resp.status_code == 200, f"Expected 200, got {poll_resp.status_code}: {poll_resp.text}"
    job_data = poll_resp.json()
    assert job_data["status"] in ("succeeded", "completed", "processing", "pending")

    # If the fallback ran in-process, it should be succeeded
    if job_data["status"] in ("succeeded", "completed"):
        res = job_data.get("result") or {}
        files = res.get("files") or {}
        for file_key in ["dashboard_html", "xlsx_model", "pdf_tearsheet", "pptx_pitchbook"]:
            if file_key in files:
                dl_resp = client.get(f"/api/v1/jobs/{job_id}/files/{file_key}")
                assert dl_resp.status_code == 200, f"Download {file_key} failed with {dl_resp.status_code}"


def test_zero_proprietary_ip_leaks():
    """
    Verify zero occurrences of proprietary IP (github.com, Jeet908, git clone)
    in src/ and app.py.
    """
    root_dir = Path(__file__).resolve().parent.parent
    src_dir = root_dir / "src"
    app_py = root_dir / "app.py"
    index_html = root_dir / "src" / "portal" / "index.html"

    forbidden_patterns = ["github.com", "Jeet908", "git clone"]
    violations = []

    files_to_check = list(src_dir.rglob("*.py")) + [app_py, index_html]
    for file_path in files_to_check:
        if "__pycache__" in str(file_path):
            continue
        try:
            content = file_path.read_text(encoding="utf-8", errors="ignore")
            for pattern in forbidden_patterns:
                if pattern in content:
                    violations.append(f"{file_path.name} contains '{pattern}'")
        except Exception:
            pass

    assert not violations, f"Found proprietary IP leaks in production files: {violations}"
