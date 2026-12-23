"""
Tests for the Hybrid Deterministic + Agentic Workflow:
  - QuantReviewerAgent & ICThesisAgent (financial_engine.reporting.quant_agents)
  - CoAMappingAgent & DataNormalizer integration (src.ingestion.coa_agent)
"""
from __future__ import annotations

import pandas as pd

from financial_engine.reporting.quant_agents import generate_ic_thesis, review_quant_anomalies
from src.ingestion.coa_agent import CoAMappingAgent
from src.ingestion.normalizer import DataNormalizer


def test_quant_reviewer_flags_anomalies_and_clean_case():
    flagged_output = {
        "Base": {
            "wacc": 0.053,
            "dcf": {
                "enterprise_value": 1000.0,
                "pv_tv": 888.0,
                "terminal_growth_rate": 0.04,
                "beta": 0.45,
            },
        }
    }
    pain_points = {
        "ccc": {"dpo": 145.0, "ccc_days": -75.0},
        "roic": {"value_destruction": True, "roic_pct": 4.2, "wacc_pct": 5.3},
    }
    report = review_quant_anomalies(
        flagged_output,
        meta={"data_tier": "Tier 3 Fallback", "fallback_used": True},
        pain_points=pain_points,
    )
    codes = {a["code"] for a in report["anomalies"]}
    assert report["status"] == "critical"
    assert {
        "LOW_BETA_WACC",
        "TV_CONCENTRATION",
        "WACC_TGR_SPREAD_NARROW",
        "WC_PAYABLES_DRIFT",
        "NEGATIVE_ROIC_SPREAD",
        "TIER3_DATA_FALLBACK",
    }.issubset(codes)

    clean_output = {
        "Base": {
            "wacc": 0.105,
            "dcf": {
                "enterprise_value": 1000.0,
                "pv_tv": 620.0,
                "terminal_growth_rate": 0.025,
                "beta": 1.05,
            },
        }
    }
    clean_report = review_quant_anomalies(clean_output)
    assert clean_report["status"] == "clean"
    assert clean_report["anomaly_count"] == 0


def test_ic_thesis_agent_grounds_company_metrics():
    engine_output = {
        "Base": {
            "wacc": 0.095,
            "income_statement": {
                "revenue": {"FY25A": 1000.0, "FY30E": 1610.5},
                "ebitda": {"FY25A": 250.0, "FY30E": 450.0},
                "gross_profit": {"FY25A": 600.0, "FY30E": 990.0},
            },
        }
    }
    meta = {
        "name": "Acme Biotech",
        "currency": "USD",
        "display_standard": "US GAAP",
        "current_market_price": 100.0,
    }
    dcf_base = {"enterprise_value": 5000.0, "price_per_share": 125.0, "net_debt": -200.0, "pv_ufcfs": [400.0, 450.0], "pv_tv": 4150.0}
    dcf_bull = {"enterprise_value": 6200.0}
    dcf_bear = {"enterprise_value": 3900.0}

    pillars = generate_ic_thesis(engine_output, meta, dcf_base, dcf_bull, dcf_bear, cagr=0.10)
    assert len(pillars) == 4
    joined = " ".join(" ".join(bullets) for _, bullets, _ in pillars)
    assert "Acme Biotech" in joined
    assert "10.0%" in joined
    assert "+25.0%" in joined
    assert "Terminal Value" in joined


def test_coa_agent_maps_nonstandard_private_ledger():
    df = pd.DataFrame(
        {
            "Ledger Head": [
                "Total Receipts",
                "Subcontracting Charges",
                "Liquid Funds",
                "Trade Debtors",
                "Total Assets",
                "Trade Creditors",
                "Bank Borrowings",
                "Total Equity and Liabilities",
            ],
            "FY24A": ["120.0", "45.0", "25.0", "18.0", "100.0", "12.0", "30.0", "100.0"],
            "FY25A": ["150.0", "55.0", "32.0", "22.0", "125.0", "15.0", "28.0", "125.0"],
        }
    )

    mapped, report = CoAMappingAgent().map_unmatched_rows(df, ["FY24A", "FY25A"], set())
    assert report["agent_used"] is True
    assert "revenue" in mapped
    assert mapped["revenue"] == [120.0, 150.0]

    normalized = DataNormalizer().normalize(
        df,
        {
            "standard": "IND_AS",
            "currency": "INR",
            "unit": "Crores",
            "multiplier": 1e7,
            "fy_end_month": 3,
            "columns": ["FY24A", "FY25A"],
        },
    )
    assert normalized.revenue == [120.0, 150.0]
    assert normalized.cogs == [45.0, 55.0]
    assert normalized.cash == [25.0, 32.0]
    assert normalized.coa_mapping_report is not None
    assert normalized.coa_mapping_report["mapped_count"] >= 2


def test_portal_ui_and_memo_include_quant_reviewer():
    from pathlib import Path
    from financial_engine.engine import FinancialEngine
    from financial_engine.reporting.executive_memo import ExecutiveMemoGenerator

    index_html = Path("src/portal/index.html").read_text(encoding="utf-8")
    valuation_js = Path("src/portal/static/modules/valuation.js").read_text(encoding="utf-8")
    assert "quant-review-panel" in index_html
    assert "renderQuantReview" in valuation_js

    model = FinancialEngine.from_template("kaveri_foods").solve(run_mc=True, mc_iterations=100)
    memo_md = ExecutiveMemoGenerator(model).render()
    assert "## 7. Automatic review" in memo_md


def test_coa_agent_llm_fallback_label_only_and_guardrails(monkeypatch):
    import json

    df = pd.DataFrame(
        {
            "Ledger Head": ["Bespoke Alpha Inflow", "Secret Numeric Line"],
            "FY24A": ["999.99", "111.11"],
            "FY25A": ["1234.56", "222.22"],
        }
    )

    # 1. Opt-in disabled by default even if API key is present
    monkeypatch.delenv("ENABLE_LLM_COA_FALLBACK", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key")
    _, rep_disabled = CoAMappingAgent().map_unmatched_rows(df, ["FY24A", "FY25A"], set())
    assert rep_disabled["llm_fallback_active"] is False

    # 2. Opt-in enabled: verify only labels are transmitted (no numbers), allowlist & >=0.75 enforced
    captured_payloads = []

    class _FakeResp:
        def __init__(self, body: bytes):
            self._body = body

        def read(self) -> bytes:
            return self._body

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def _fake_urlopen(req, timeout=5.0):
        assert timeout == 5.0
        body_str = req.data.decode("utf-8")
        captured_payloads.append(body_str)
        # Ensure zero numeric ledger values leave the server
        assert "999.99" not in body_str
        assert "1234.56" not in body_str
        content = json.dumps([
            {"raw_label": "Bespoke Alpha Inflow", "canonical_field": "revenue", "confidence": 0.91},
            {"raw_label": "Secret Numeric Line", "canonical_field": "not_a_real_field", "confidence": 0.99},
        ])
        return _FakeResp(json.dumps({"choices": [{"message": {"content": content}}]}).encode("utf-8"))

    monkeypatch.setenv("ENABLE_LLM_COA_FALLBACK", "1")
    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen)

    mapped, rep_enabled = CoAMappingAgent().map_unmatched_rows(df, ["FY24A", "FY25A"], set())
    assert len(captured_payloads) == 1
    assert rep_enabled["llm_fallback_active"] is True
    assert rep_enabled["llm_status"] == "ok"
    assert mapped["revenue"] == [999.99, 1234.56]
    assert "Secret Numeric Line" in rep_enabled["unmapped_labels"]
