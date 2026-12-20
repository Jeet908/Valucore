"""Pain points and the scenario deck show only real figures; missing inputs stay empty."""
from pathlib import Path

from financial_engine.reporting.pain_points import diagnose, diagnose_pain_points

FULL = {
    "revenue": [900.0, 1000.0], "cogs": [600.0, 650.0], "ebitda": [180.0, 200.0], "ebit": [150.0, 170.0],
    "sga": [100.0, 110.0], "accounts_receivable": [120.0, 130.0], "inventory": [80.0, 90.0],
    "accounts_payable": [70.0, 75.0], "total_debt": [300.0, 280.0], "total_equity": [500.0, 560.0],
    "tax_rate": [0.25, 0.25], "enterprise_value": 2400.0,
}
LEDGER_ONLY = {k: FULL[k] for k in ("revenue", "cogs", "accounts_receivable", "inventory", "accounts_payable")}


def test_full_data_still_gives_every_figure():
    report = diagnose(FULL, wacc=0.11)
    assert report.roic.available is True
    assert report.roic.wacc_pct == 11.0
    assert report.ccc.ev_unlock_pct is not None
    from src.mesh.regulatory_mesh import get_live_benchmark_multiples

    bench = get_live_benchmark_multiples(region="US", sector="Food Processing")
    items = diagnose_pain_points(FULL, wacc=0.11, peer_benchmark=bench)
    assert all(i["implied_ev_unlock"] is not None for i in items)
    # Without a sourced industry figure there is no ROIC gap, so no ROIC unlock either.
    roic = next(i for i in diagnose_pain_points(FULL, wacc=0.11) if i["category"] == "Capital Allocation")
    assert roic["industry_benchmark"] is None and roic["implied_ev_unlock"] is None


def test_no_wacc_means_no_wacc_based_figures():
    report = diagnose(FULL)
    assert report.roic.available is False
    assert report.ccc.ev_unlock_pct is None
    roic = next(i for i in diagnose_pain_points(FULL) if i["category"] == "Capital Allocation")
    assert roic["client_value"] is None and roic["implied_ev_unlock"] is None
    assert "Not available" in roic["summary"]


def test_no_tax_rate_leaves_roic_out_instead_of_assuming_25_percent():
    data = {k: v for k, v in FULL.items() if k != "tax_rate"}
    assert diagnose(data, wacc=0.11).roic.available is False


def test_no_enterprise_value_is_not_replaced_by_twice_revenue():
    data = {k: v for k, v in FULL.items() if k != "enterprise_value"}
    assert diagnose(data, wacc=0.11).ccc.ev_unlock_pct is None
    for item in diagnose_pain_points(data, wacc=0.11):
        assert item["valuation_alpha_pct"] is None


def test_a_ledger_without_ebit_or_wacc_still_diagnoses_working_capital():
    items = diagnose_pain_points(LEDGER_ONLY)
    ccc = next(i for i in items if i["category"] == "Working Capital & CCC")
    assert ccc["client_value"] > 0
    assert [i["priority_rank"] for i in items] == [1, 2, 3]


def test_tax_rate_given_as_a_percentage_is_read_as_one():
    data = {**FULL, "tax_rate": [25.0]}
    assert diagnose(data, wacc=0.11).roic.nopat == diagnose(FULL, wacc=0.11).roic.nopat


def test_the_app_has_no_made_up_fallbacks_left():
    js = Path(__file__).resolve().parents[1].joinpath("src/portal/static/modules/valuation.js").read_text(encoding="utf-8")
    for invented in ("c.wacc || 9.0", "revenue_cagr || 10.0", "ebitda_margin || 25.0", "basePrice * 1.22",
                     "basePrice * 0.82", "vs_base_pct || -18", "vs_base_pct || 22", "'+8.5% EV'", "'38d'",
                     "'18.5%'", "'16.2%'"):
        assert invented not in js, invented


def test_a_missing_ebit_or_capital_is_not_read_as_zero():
    assert diagnose({**FULL, "ebit": [None]}, wacc=0.11).roic.available is False
    assert diagnose({**FULL, "total_debt": [None]}, wacc=0.11).roic.available is False
    reported_zero = diagnose({**FULL, "ebit": [0.0]}, wacc=0.11)
    assert reported_zero.roic.available is True and reported_zero.roic.roic_pct == 0.0


def test_quant_review_never_calls_an_unchecked_roic_clean():
    from financial_engine.reporting.quant_agents import review_quant_anomalies

    pp = diagnose(LEDGER_ONLY).to_dict()
    review = review_quant_anomalies({"Base": {}}, {}, pain_points=pp)
    assert review["status"] != "clean"
    assert any(a["code"] == "ROIC_SPREAD_NOT_EVALUATED" for a in review["anomalies"])


def test_the_deck_ignores_the_private_price_placeholder():
    js = Path(__file__).resolve().parents[1].joinpath("src/portal/static/modules/valuation.js").read_text(encoding="utf-8")
    assert "fair == null || fair <= 0" in js


def test_comps_without_peers_or_industry_is_unavailable_not_invented():
    from financial_engine.valuation.comps import run_comps_analysis

    res = run_comps_analysis(100.0, 50.0, 400.0, 20.0, 10.0, region="US", sector="Artisanal pottery")
    assert res.basis == "unavailable"
    assert res.peers == [] and res.implied_price_per_share is None
    assert "pottery" in res.basis_note


def test_wacc_fallback_only_borrows_damodaran_usd_rates_for_us():
    from financial_engine.benchmarks import usd_cost_of_capital_inputs
    from financial_engine.core.types import ValuationInputs
    from financial_engine.valuation.wacc import calculate_wacc

    inputs = ValuationInputs(risk_free_rate=0.0, equity_risk_premium=0.0)
    us = calculate_wacc(inputs, 0.25, region="US", sector="Technology")
    usd = usd_cost_of_capital_inputs()
    assert us.risk_free_rate == usd["risk_free_rate"]
    assert us.equity_risk_premium == usd["equity_risk_premium"]
    assert us.missing_inputs == ()
    # No sourced fallback outside US: a regional request with missing inputs is refused.
    import pytest

    with pytest.raises(ValueError, match="missing risk_free_rate, equity_risk_premium"):
        calculate_wacc(inputs, 0.25, region="INDIA", sector="Technology")
    # Without a region the caller gets the result flagged as incomplete.
    assert calculate_wacc(inputs, 0.25).missing_inputs == ("risk_free_rate", "equity_risk_premium")


def test_benchmark_matching_review_cases():
    from financial_engine.benchmarks import dataset, industry_benchmark, region_key

    assert region_key("United States") == "US" and region_key("united  states") == "US"
    for code, key in (("JP", "APAC"), ("Hong Kong", "APAC"), ("AU", "APAC"), ("DE", "UK_EU"), ("GB", "UK_EU"), ("IND", "INDIA")):
        assert region_key(code) == key
    for aggregate in ("Total Market", "Total Market (without financials)", "Grand Total"):
        assert industry_benchmark("UK_EU", aggregate) is None
        assert industry_benchmark("US", aggregate) is None
    for region in dataset()["regions"].values():
        assert not {"Total Market", "Grand Total"} & set(region["industries"])


def test_excel_error_cells_are_not_stored_as_figures():
    from financial_engine.benchmarks import dataset

    india = dataset()["regions"]["INDIA"]["industries"]
    # These cells hold Excel errors in EVAIndia.xls; their error codes are not figures.
    assert india["Homebuilding"]["cost_of_capital_pct"] is None
    assert india["Banks (Regional)"]["roic_wacc_spread_bps"] is None


def test_region_date_is_its_oldest_source_file():
    from financial_engine.benchmarks import dataset

    for region in dataset()["regions"].values():
        assert region["updated"] == min(f["updated"] for f in region["files"].values())
    # Damodaran's EVAGlobal.xls is the January 2025 edition, a year behind the rest.
    assert dataset()["regions"]["APAC"]["updated"] == "2025-01-05"


def test_zero_margin_gap_gives_zero_opportunity_and_no_upward_ccc_target():
    from src.mesh.regulatory_mesh import get_live_benchmark_multiples

    bench = get_live_benchmark_multiples(region="US", sector="Food Processing")
    items = {i["category"]: i for i in diagnose_pain_points(FULL, wacc=0.11, peer_benchmark=bench)}
    margin = items["Operating Margins"]
    assert margin["gap_to_benchmark"] == 0.0
    assert margin["annual_ebitda_opportunity"] == 0.0
    # US Semiconductor's published CCC is far longer than FULL's, so the gap is zero.
    semis = get_live_benchmark_multiples(region="US", sector="Semiconductor")
    assert semis["benchmarks"]["ccc"] > 100
    ccc = next(i for i in diagnose_pain_points(FULL, wacc=0.11, peer_benchmark=semis)
               if i["category"] == "Working Capital & CCC")
    assert ccc["gap_to_benchmark"] == 0.0
    assert "toward the" not in ccc["growth_prescription"]
    assert "already at or below" in ccc["growth_prescription"]


def test_bank_comps_explains_missing_multiple():
    from financial_engine.valuation.comps import run_comps_analysis

    res = run_comps_analysis(100.0, 50.0, 400.0, 0.0, 10.0, region="US", sector="Regional bank")
    assert res.basis == "unavailable"
    assert "Banks (Regional)" in res.basis_note and "no EV/EBITDA" in res.basis_note


def test_pptx_startup_slide_shows_dash_for_missing_metrics():
    from types import SimpleNamespace

    from pptx import Presentation

    from src.exporters.executive_pack import ExecutivePackCompiler

    exporter = ExecutivePackCompiler.__new__(ExecutivePackCompiler)
    prs = Presentation()
    base = {"startup_metrics": SimpleNamespace(arr=12.0)}  # every other metric missing
    exporter._slide_7_sensitivity_football_field(
        prs, {"currency": "USD"}, base, {"enterprise_value": 100.0}, {}, {}, True, None
    )
    cells = [
        cell.text
        for shape in prs.slides[-1].shapes
        if shape.has_table
        for row in shape.table.rows
        for cell in row.cells
    ]
    for stand_in in ("14.4", "122", "0.03", "0.8", "1.5", "24 Months"):
        assert not any(stand_in in c for c in cells), stand_in
    assert "12.0" in " ".join(cells)
    assert cells.count("—") >= 6 + 8  # 6 missing metrics + LTV/CAC; 8 missing scenario cells
