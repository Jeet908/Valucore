"""
Regression tests for:
1. ValuCore Institutional Data Lake (Big-4 private advisory benchmarks, Global Banks, Fortune/Global 500)
2. Zero-COGS / Debt-free 3-statement & executive memo invariants
3. Upload Pipeline Hardening (formatted numbers, regex collision fixes, Trial Balance CSV,
   multi-sheet Excel, JSON array routing, and 0-byte empty file rejection)
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
from fastapi.testclient import TestClient

from app import app
from financial_engine.schedules.working_capital import build_working_capital_schedule
from src.cli import process_file
from src.datalake import EntityType, ModelArchetype, entity_hydrator, institutional_catalog
from src.engine.drivers import ProjectedDrivers
from src.engine.model3s import ThreeStatementModel
from src.ingestion.normalizer import DataNormalizer, _extract_series, named_rows, _parse_financial_number


def test_datalake_contains_big4_global_banks_and_fortune500():
    stats = institutional_catalog.summary_stats()
    assert stats["private_advisory_benchmarks"] == 4
    assert stats["global_banks"] >= 35
    assert stats["fortune500_tagged"] >= 150
    assert stats["total_entities"] >= 250

    for eid in ("ADV:DELOITTE", "ADV:PWC", "ADV:EY", "ADV:KPMG"):
        ent = institutional_catalog.get(eid)
        assert ent is not None
        assert ent.entity_type == EntityType.PRIVATE_ADVISORY_BENCHMARK
        assert ent.model_archetype == ModelArchetype.ADVISORY_PARTNERSHIP
        assert ent.is_public is False
        assert ent.ticker is None
        assert ent.valuation_basis == "enterprise_value_only"

    for ticker in ("JPM", "HSBA.L", "BNP.PA", "HDFCBANK.NS", "8306.T"):
        bank = institutional_catalog.get(ticker)
        assert bank is not None
        assert bank.model_archetype == ModelArchetype.BANK_FI


def test_datalake_hydrator_and_api_endpoints():
    deloitte = entity_hydrator.hydrate("ADV:DELOITTE")
    assert deloitte.model_archetype == ModelArchetype.ADVISORY_PARTNERSHIP
    assert deloitte.company_data["is_public"] is False
    assert deloitte.company_data["ticker"] is None
    assert deloitte.company_data["inventory"] == [0.0, 0.0, 0.0]

    jpm = entity_hydrator.hydrate("US:JPM")
    assert jpm.model_archetype == ModelArchetype.BANK_FI
    accounts = jpm.company_data["historicals"]
    assert not any(accounts["inventory"])
    assert accounts["total_equity"] == [100.0, 105.0, 111.0, 118.0]

    client = TestClient(app)
    r_stats = client.get("/api/v1/datalake/stats")
    assert r_stats.status_code == 200
    assert r_stats.json()["stats"]["private_advisory_benchmarks"] == 4

    r_adv = client.get("/api/v1/datalake/benchmarks/advisory")
    assert r_adv.status_code == 200
    assert r_adv.json()["total"] == 4

    r_banks = client.get("/api/v1/datalake/entities?universe_tag=global_banks&limit=50")
    assert r_banks.status_code == 200
    assert r_banks.json()["total"] >= 35

    r_top = client.get("/api/v1/market/top100?limit=10")
    assert r_top.status_code == 200
    assert len(r_top.json()["champions"]) == 10


def test_zero_cogs_working_capital_and_debt_free_model3s():
    wc = build_working_capital_schedule(
        hist_revenue=[100.0, 110.0],
        hist_cogs=[0.0, 0.0],
        hist_ar=[20.0, 22.0],
        hist_inv=[0.0, 0.0],
        hist_ap=[10.0, 11.0],
        proj_revenue=[120.0],
        proj_cogs=[0.0],
        proj_dso=[70.0],
        proj_dio=[0.0],
        proj_dpo=[0.0],
    )
    assert wc.inventory_days[:2] == [0.0, 0.0]
    assert wc.payable_days[:2] == [0.0, 0.0]

    # Debt-free company must maintain Assets == Liabilities + Equity (0.00 discrepancy)
    drivers = ProjectedDrivers(
        revenue_cagr=0.10,
        revenue_growth=0.10,
        avg_gross_margin=0.50,
        avg_ebitda_margin=0.25,
        dso_days=50.0,
        dii_days=60.0,
        dpo_days=70.0,
        capex_intensity=0.05,
        depreciation_rate=0.08,
        interest_rate=0.08,
        effective_tax_rate=0.25,
        dividend_payout=0.20,
        debt_repayment_annual=30.0,
    )
    model = ThreeStatementModel().build(
        hist={
            "periods": ["FY23A", "FY24A"],
            "revenue": [100.0, 120.0],
            "cogs": [50.0, 60.0],
            "cash": [30.0, 40.0],
            "receivables": [15.0, 18.0],
            "inventory": [10.0, 12.0],
            "net_fixed_assets": [45.0, 50.0],
            "payables": [12.0, 14.0],
            "debt": [0.0, 0.0],
            "share_capital": [50.0, 50.0],
            "retained_earnings": [38.0, 56.0],
        },
        drivers=drivers,
        n_years=5,
    )
    for ta, tle in zip(model.bs_total_assets, model.bs_total_liab_equity):
        assert abs(ta - tle) < 1e-6


def test_normalizer_formatted_numbers_and_regex_collisions():
    assert _parse_financial_number("$1,234.50") == 1234.50
    assert _parse_financial_number("(450.00)") == -450.00
    assert _parse_financial_number("₹2,400") == 2400.0
    assert _parse_financial_number("—") is None
    assert _parse_financial_number("NIL") is None
    assert _parse_financial_number("Infinity") is None  # Python reads this word as a number

    df = pd.DataFrame(
        {
            "Particulars": [
                "Revenue from Operations",
                "Profit Before Tax",
                "Income Tax Expense",
                "Changes in Inventories",
                "Inventories",
                "Loans and Advances",
                "Long Term Borrowings",
            ],
            "FY24": ["$1,000.00", "250.00", "(62.50)", "(15.00)", "80.00", "25.00", "150.00"],
        }
    )
    rows = named_rows(df, ["FY24"])
    assert _extract_series(rows, "tax", 1) == [-62.50]
    assert _extract_series(rows, "inventory", 1) == [80.00]
    assert _extract_series(rows, "debt", 1) == [150.00]

    norm = DataNormalizer().normalize(
        df,
        {"standard": "US_GAAP", "currency": "USD", "unit": "Millions", "multiplier": 1e6, "fy_end_month": 12, "columns": ["FY24"]},
    )
    # Negative tax convention normalized to positive magnitude
    assert norm.tax == [62.50]


def test_sample_trial_balance_csv_and_multisheet_excel_and_empty_upload(tmp_path: Path):
    # 1. Portal's own sample_trial_balance.csv must process end-to-end
    tb_csv = Path("src/portal/static/templates/sample_trial_balance.csv")
    out_dir = tmp_path / "tb_out"
    res = process_file(str(tb_csv), output_dir=str(out_dir))
    assert Path(res["xlsx_path"]).is_file()
    assert Path(res["pdf_path"]).is_file()

    # 2. Multi-sheet Excel where Sheet 0 is Cover and Sheet 1 has Financials
    xlsx_path = tmp_path / "multisheet_model.xlsx"
    with pd.ExcelWriter(xlsx_path, engine="openpyxl") as writer:
        pd.DataFrame({"Cover": ["Confidential Presentation", "Prepared for Board"]}).to_excel(
            writer, sheet_name="Cover", index=False
        )
        pd.DataFrame(
            {
                "Particulars (Rs in crores)": ["Revenue", "COGS", "EBITDA", "Cash", "Total Assets", "Debt", "Total Equity"],
                "FY23": [800, 450, 200, 120, 900, 100, 500],
                "FY24": [950, 520, 240, 150, 1050, 90, 620],
            }
        ).to_excel(writer, sheet_name="Financials", index=False)

    res_xl = process_file(str(xlsx_path), output_dir=str(tmp_path / "xl_out"))
    assert Path(res_xl["xlsx_path"]).is_file()

    # 3. Empty 0-byte upload must fail with HTTP 400 (not hang or fabricate dummy company)
    client = TestClient(app)
    r_empty = client.post(
        "/api/v1/model/generate-pack",
        headers={"X-Guest-Run": "1"},
        files={"file": ("empty.csv", b"", "text/csv")},
    )
    assert r_empty.status_code == 400


def test_big4_and_global_bank_full_valuation_pipeline(tmp_path: Path):
    from discover_and_run import run_discovery_pipeline

    for eid in ("ADV:DELOITTE", "US:JPM", "HK:0939.HK"):
        ws = tmp_path / eid.replace(":", "_").replace(".", "_")
        ws.mkdir(parents=True, exist_ok=True)
        res = run_discovery_pipeline(
            entity_id=eid,
            mc_iterations=500,
            quiet=True,
            workspace_root=ws,
        )
        model = res["engine_a_model"]
        assert model.audit_certificate.is_valid is True
        assert model.enterprise_value > 0
        assert model.equity_value > 0
        assert model.value_per_share > 0
        assert Path(res["paths"]["pack_xlsx"]).is_file()
        assert Path(res["paths"]["pack_pdf"]).is_file()
        assert Path(res["paths"]["pack_pptx"]).is_file()
        assert Path(res["paths"]["pack_zip"]).is_file()


def test_multitab_three_statement_merge_and_inspect_upload_and_bank_excess_return(tmp_path: Path):
    # 1. Multi-tab Excel with Cover + separate Income Statement + Balance Sheet + Cash Flow tabs
    xlsx_multi = tmp_path / "three_tab_model.xlsx"
    with pd.ExcelWriter(xlsx_multi, engine="openpyxl") as writer:
        pd.DataFrame({"Title": ["Confidential Model"]}).to_excel(writer, sheet_name="Cover", index=False)
        pd.DataFrame(
            {
                "Particulars": ["Revenue from Operations", "Cost of Goods Sold", "EBITDA", "Depreciation", "Income Tax Expense", "Profit After Tax"],
                "FY23": [1000, 580, 220, 40, 40, 120],
                "FY24": [1150, 650, 260, 45, 48, 145],
            }
        ).to_excel(writer, sheet_name="Income_Statement", index=False)
        pd.DataFrame(
            {
                "Particulars": ["Cash & Equivalents", "Trade Receivables", "Inventories", "Total Assets", "Total Debt", "Total Equity"],
                "FY23": [150, 120, 90, 900, 180, 520],
                "FY24": [190, 140, 100, 1050, 160, 645],
            }
        ).to_excel(writer, sheet_name="Balance_Sheet", index=False)
        pd.DataFrame(
            {
                "Particulars": ["Net Cash from Operating Activities", "Capital Expenditure"],
                "FY23": [160, 50],
                "FY24": [195, 55],
            }
        ).to_excel(writer, sheet_name="Cash_Flow", index=False)

    client = TestClient(app)
    with open(xlsx_multi, "rb") as f:
        r_insp = client.post(
            "/api/v1/model/inspect-upload",
            files={"file": (xlsx_multi.name, f, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
    assert r_insp.status_code == 200
    body = r_insp.json()
    assert body["summary"]["latest_revenue"] == 1150.0
    assert body["summary"]["latest_total_assets"] == 1050.0
    assert body["unit"] is None, "the file does not say, and nothing is guessed"

    # 2. Native Bank Excess Return valuation
    from financial_engine.valuation.bank_valuation import run_bank_excess_return_valuation

    bank_res = run_bank_excess_return_valuation(
        opening_equity=300.0,
        proj_pat=[48.0, 52.0, 56.0, 60.0, 64.0],
        proj_equity=[330.0, 362.0, 396.0, 432.0, 470.0],
        cost_of_equity=0.105,
        terminal_growth_rate=0.03,
        shares_outstanding=3.0,
    )
    assert bank_res.implied_equity_value > 300.0
    assert bank_res.implied_pb > 1.0
    assert bank_res.roe_ke_spread_bps > 0
    assert bank_res.value_per_share > 100.0
    assert len(bank_res.cet1_constrained_fcfe) == 5
