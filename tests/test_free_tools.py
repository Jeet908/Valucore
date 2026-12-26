"""Free calculator pages: served, listed in the sitemap, and their JS logic tests pass."""
import json
import shutil
import subprocess  # nosec B404 - runs the repo's own Node unit tests
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import app

ROOT = Path(__file__).resolve().parents[1]


def test_rule_11ua_page_is_served_and_listed():
    client = TestClient(app)
    page = client.get("/tools/rule-11ua-calculator")
    assert page.status_code == 200
    assert "(A + B + C + D − L) × PV ÷ PE" in page.text
    assert "/static/modules/rule11ua_page.js" in page.text
    assert client.get("/static/modules/rule11ua.js").status_code == 200
    assert "/tools/rule-11ua-calculator" in client.get("/sitemap.xml").text


def test_dcf_page_is_served_and_listed():
    client = TestClient(app)
    page = client.get("/tools/dcf-calculator")
    assert page.status_code == 200
    assert "/static/modules/dcf_page.js" in page.text
    assert client.get("/static/tools.css").status_code == 200
    assert "/tools/dcf-calculator" in client.get("/sitemap.xml").text


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_dcf_calculator_matches_the_engine():
    """The browser calculator must give the same answer as Parvouch's own DCF engine."""
    from src.engine.dcf import DCFEngine

    out = subprocess.run(  # nosec B603 - fixed arguments, no user input
        [shutil.which("node"), str(ROOT / "tests" / "js" / "dcf_fixture.mjs"), "--print"],
        capture_output=True, text=True, timeout=60, check=True,
    )
    payload = json.loads(out.stdout)
    i, js = payload["input"], payload["result"]
    tax = i["taxPct"] / 100

    # Independent Python projection of FCFF.
    fcff, prev = [], i["baseRevenue"]
    for _ in range(5):
        rev = prev * (1 + i["growthPct"] / 100)
        dep = rev * i["daPct"] / 100
        ebit = rev * i["ebitdaMarginPct"] / 100 - dep
        fcff.append(ebit * (1 - tax) + dep - rev * i["capexPct"] / 100 - (rev - prev) * i["nwcPct"] / 100)
        prev = rev

    engine = DCFEngine()
    wacc = engine.compute_wacc(
        equity_risk_premium=i["erpPct"] / 100, beta=i["beta"],
        risk_free=(i["riskFreePct"] + i["premiumPct"]) / 100,  # premium folded into the base rate
        pretax_cod=i["costOfDebtPct"] / 100, tax_rate=tax, debt_weight=i["debtWeightPct"] / 100,
    )
    g = i["terminalGrowthPct"] / 100
    tv = engine.compute_terminal_value(fcff, wacc, g, method="gordon")
    dcf = engine.compute_dcf(fcff, tv, wacc, periods=[str(n) for n in range(5)], shares=i["shares"], net_debt=i["netDebt"])

    assert js["wacc"] == pytest.approx(wacc, rel=1e-12)
    assert [r["fcff"] for r in js["rows"]] == pytest.approx(fcff, rel=1e-12)
    assert js["enterpriseValue"] == pytest.approx(dcf["enterprise_value"], rel=1e-12)
    assert js["perShare"] == pytest.approx(dcf["price_per_share"], rel=1e-12)


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_rule_11ua_logic_node_suite_passes():
    node = shutil.which("node")
    # Pass files, not the folder: Node 24 treats a folder argument as a module to load.
    test_files = sorted(str(path) for path in (ROOT / "tests" / "js").glob("*.test.mjs"))
    assert test_files, "no Node test files found"
    result = subprocess.run(  # nosec B603 - fixed arguments, no user input
        [node, "--test", *test_files],
        capture_output=True, text=True, timeout=120, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
