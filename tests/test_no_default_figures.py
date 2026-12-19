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
    items = diagnose_pain_points(FULL, wacc=0.11)
    assert all(i["implied_ev_unlock"] is not None for i in items)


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
