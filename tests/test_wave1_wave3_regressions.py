"""
Dedicated regression tests for Wave 1 (Core Valuation & Global Accuracy),
Wave 2 (Audit Authenticity, Provenance & Formula Checking), and
Wave 3 (Commercial Gates, Legal & Security Hardening).
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import openpyxl
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import app
from financial_engine.audit.provenance import build_provenance_ledger
from financial_engine.valuation.bank_valuation import run_bank_excess_return_valuation
from financial_engine.valuation.comps import run_comps_analysis
from src.datalake.hydrator import EntityHydrator
from src.datalake.schemas import EntityType, ModelArchetype, UniverseEntity
from src.engine.dcf import DCFEngine
from src.exporters.formula_checker import FormulaChecker
from src.exporters.tabs.tab_01_exec_summary import build_exec_summary
from src.exporters.tabs.tab_07_dcf import build_dcf
from src.exporters.tabs.tab_08_raw_data import build_raw_data
from src.exporters.tabs.tab_09_audit_ledger import build_audit_ledger
from src.ingestion.live_web_scraper import LiveWebScraper
from src.portal.security import _secure_cookies, check_csrf


def test_wave1_sovereign_capm_defaults_and_tier3_fx_scaling():
    """Verify sovereign CAPM defaults (incl. SEK/JPY/GBP/EUR) and non-USD Tier-3 FX scaling."""
    rf_jp, _, tgr_jp = LiveWebScraper._capm_defaults("JPY")
    rf_se, _, _ = LiveWebScraper._capm_defaults("SEK")
    rf_in, _, tgr_in = LiveWebScraper._capm_defaults("INR")
    assert rf_jp < 0.02 and tgr_jp < 0.02
    assert rf_se < 0.04
    assert rf_in > 0.06 and tgr_in == 0.045

    ent = UniverseEntity(
        entity_id="JP:7203.T",
        name="Toyota Motor Corp",
        ticker="7203.T",
        entity_type=EntityType.PUBLIC_EQUITY,
        model_archetype=ModelArchetype.CORPORATE,
        region="APAC",
        country="Japan",
        currency="JPY",
        accounting_standard="IFRS",
        gics_sector="Consumer Discretionary",
        sub_industry="Automobiles",
        annual_revenue_usd=312.0,
        market_cap_usd=260.0,
        universe_tags=["global500"],
    )
    with patch.object(LiveWebScraper, "discover_and_extract", side_effect=RuntimeError("offline")):
        payload, tier, _ = EntityHydrator()._hydrate_corporate(ent)

    assert "Tier 3" in tier
    # Revenue in JPY Billions (~312 USD / 0.0066 ~ 47,000B), never unscaled 312.0
    assert payload["revenue"][-1] > 1000.0
    assert payload["shares_outstanding"] > 1.0
    assert payload["current_market_price"] < payload["revenue"][-1]


def test_wave1_bank_clean_surplus_fcfe_and_dcf_ufcf_and_comps():
    """Verify bank CET1 clean-surplus FCFE, DCFEngine.compute_dcf ufcf key, and US comps routing."""
    b_res = run_bank_excess_return_valuation(
        opening_equity=1000.0,
        proj_pat=[140.0, 155.0, 170.0],
        proj_equity=[1060.0, 1130.0, 1210.0],
        cost_of_equity=0.10,
        terminal_growth_rate=0.03,
        shares_outstanding=100.0,
    )
    assert b_res.cet1_constrained_fcfe == [80.0, 85.0, 90.0]
    assert b_res.implied_equity_value > 1000.0

    dcf_out = DCFEngine().compute_dcf(
        ufcf=[80.0, 90.0, 100.0],
        tv=1500.0,
        wacc=0.10,
        periods=["FY25E", "FY26E", "FY27E"],
        shares=10.0,
        net_debt=50.0,
    )
    assert "ufcf" in dcf_out and len(dcf_out["ufcf"]) == 3

    comps_fin = run_comps_analysis(
        target_ebitda=50000.0,
        target_net_income=35000.0,
        target_revenue=120000.0,
        target_net_debt=0.0,
        shares_outstanding=1000.0,
        region="US",
        sector="Financials - Diversified Banks",
    )
    # Damodaran publishes no EV/EBITDA for banks (the multiple does not apply to them),
    # so a bank gets no comps value rather than another industry's multiple.
    assert comps_fin.basis == "unavailable"
    assert comps_fin.peers == [] and comps_fin.implied_price_per_share is None


def test_wave1_excel_sensitivity_and_exec_summary_links():
    """Verify tab_07_dcf uses B30 (Last Year UFCF) and tab_01 links F30:F32."""
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    engine_output = {
        "Base": {
            "wacc": 0.10,
            "income_statement": {
                "revenue": {"FY23A": 80.0, "FY24A": 90.0, "FY25E": 100.0, "FY26E": 110.0, "FY27E": 120.0},
            },
            "dcf": {
                "enterprise_value": 1200.0,
                "equity_value": 1000.0,
                "price_per_share": 100.0,
                "net_debt": 200.0,
                "shares": 10.0,
                "terminal_growth_rate": 0.03,
                "pv_ufcfs": [80.0, 85.0, 90.0],
                "ufcf": [90.0, 100.0, 110.0],
            },
        },
        "Bull": {"dcf": {"enterprise_value": 1500.0, "equity_value": 1300.0, "price_per_share": 130.0}},
        "Bear": {"dcf": {"enterprise_value": 900.0, "equity_value": 700.0, "price_per_share": 70.0}},
    }
    meta = {"name": "TestCo", "currency": "USD", "unit": "Billions", "standard": "US_GAAP", "fy_end_month": 12}
    ws_exec = build_exec_summary(wb, engine_output, meta)
    ws_dcf = build_dcf(wb, engine_output)

    assert ws_exec["E13"].value == "='07_DCF_&_Sensitivity'!F30"
    assert ws_exec["E14"].value == "='07_DCF_&_Sensitivity'!F31"
    assert ws_exec["E15"].value == "='07_DCF_&_Sensitivity'!F32"

    center_formula = str(ws_dcf.cell(50, 4).value)
    assert "(B30*(1+" in center_formula
    assert "(B35*(1+" not in center_formula


def test_wave2_formula_injection_formula_checker_and_audit_authenticity(tmp_path: Path):
    """Verify CWE-1236 escaping, FormulaChecker evaluation/raw checks, and authentic audit flags."""
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    prov = build_provenance_ledger(
        job_id="JOB-REG-TEST",
        raw_input=b"raw",
        coa_mapping={"revenue": "us-gaap:Revenues"},
        model_data={
            "revenue": 500.0,
            "ebitda": 120.0,
            "bs_total_assets": 800.0,
            "cf_operating": 95.0,
            "enterprise_value": 1200.0,
            "equity_value": 1000.0,
            "value_per_share": 100.0,
        },
    )
    normalized = {
        "periods": ["=HYPERLINK(\"http://evil.com\")", "FY24A"],
        "revenue": [100.0, 120.0],
        "metadata": {"name": "AT&T & Co.", "provenance_ledger": prov},
        "custom_note": "+1+1",
    }
    ws_raw = build_raw_data(wb, normalized)
    assert str(ws_raw.cell(4, 2).value).startswith("'=HYPERLINK")
    assert str(ws_raw.cell(7, 2).value).startswith("'+1+1")

    ws_calc = wb.create_sheet("03_Income_Statement")
    ws_calc["A1"] = "=IFERROR(10/0, \"#N/A\")"
    ws_calc["A2"] = "='MissingSheet'!B5"
    ws_calc["A3"] = "#DIV/0!"
    ws_raw["D10"] = "=1+1"

    merkle_ret = build_audit_ledger(
        wb,
        {"Base": {"dcf": {"enterprise_value": 1200.0, "equity_value": 1000.0, "price_per_share": 100.0}}},
        normalized_financials=normalized,
        metadata={"name": "AT&T & Co.", "provenance_ledger": prov, "audit_passed": False, "max_discrepancy": 12.5},
    )
    ws_audit = wb["09_Audit_&_Lineage_Ledger"]
    assert merkle_ret == prov.stage_4_merkle_root_sha256
    assert ws_audit["B5"].value == prov.stage_4_merkle_root_sha256
    assert "DISCREPANCY_DETECTED" in str(ws_audit["B9"].value)

    xlsx_path = tmp_path / "audit_check.xlsx"
    wb.save(xlsx_path)
    wb.close()

    res = FormulaChecker().scan(str(xlsx_path))
    assert res.has_errors is True
    coords = {(s, c) for s, c, _ in res.error_cells}
    assert ("03_Income_Statement", "A1") not in coords
    assert ("03_Income_Statement", "A2") in coords
    assert ("03_Income_Statement", "A3") in coords
    assert ("08_Raw_Data", "D10") in coords


def test_wave3_security_cors_csp_legal_and_csrf(monkeypatch: pytest.MonkeyPatch):
    """Verify ValuCore health/legal pages, CSP unpkg style-src, CORS Vary/403, and CSRF hardening."""
    client = TestClient(app)

    health = client.get("/api/v1/health")
    assert health.status_code == 200
    assert health.json()["service"] == "ValuCore Analytics"
    assert "https://unpkg.com" in health.headers.get("content-security-policy", "")
    assert "form-action 'self'" in health.headers.get("content-security-policy", "")

    terms = client.get("/terms")
    privacy = client.get("/privacy")
    assert terms.status_code == 200 and "Before accepting paid customers" not in terms.text
    assert privacy.status_code == 200 and "Before public launch" not in privacy.text

    bad_opt = client.options("/api/v1/public/indices", headers={"Origin": "https://evil.example.com"})
    assert bad_opt.status_code == 403

    good_opt = client.options("/api/v1/public/indices", headers={"Origin": "https://valucore.onrender.com"})
    assert good_opt.status_code == 200
    assert good_opt.headers.get("vary") == "Origin"

    # Dummy x-api-key or x-guest-run header without auth_context must NOT bypass CSRF
    dummy_req = SimpleNamespace(
        headers={"x-api-key": "fake_key", "x-guest-run": "1"},
        cookies={},
        session={},
        state=SimpleNamespace(),
    )
    with pytest.raises(HTTPException) as exc_info:
        check_csrf(dummy_req)
    assert exc_info.value.status_code == 403

    monkeypatch.setenv("APP_ENV", "prod")
    assert _secure_cookies() is True
