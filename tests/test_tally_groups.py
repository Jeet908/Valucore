"""Tally group exports must map every primary group and keep the balance sheet tied."""

import pandas as pd
import pytest

from src.ingestion.ingester import UniversalIngester
from src.ingestion.tally_groups import looks_like_tally, map_tally_groups

TALLY_ROWS = [
    ("Sharma Precision Components Pvt Ltd", None, None),
    ("Profit & Loss A/c (Rs in lakhs)", "FY2023-24", "FY2024-25"),
    ("Sales Accounts", 1380, 1560),
    ("Purchase Accounts", 690, 770),
    ("Direct Expenses", 160, 175),
    ("Indirect Expenses", 235, 255),
    ("Depreciation", 45, 50),
    ("Interest on Loans", 28, 25),
    ("Provision for Tax", 55, 71),
    ("Nett Profit", 167, 214),
    ("Balance Sheet", None, None),
    ("Capital Account", 100, 100),
    ("Reserves & Surplus", 467, 681),
    ("Loans (Liability)", 230, 200),
    ("Sundry Creditors", 170, 185),
    ("Duties & Taxes", 46, 52),
    ("Fixed Assets", 410, 440),
    ("Closing Stock", 185, 210),
    ("Sundry Debtors", 260, 300),
    ("Cash-in-Hand", 12, 14),
    ("Bank Accounts", 101, 199),
    ("Loans & Advances (Asset)", 45, 55),
]


@pytest.fixture
def tally_xlsx(tmp_path):
    path = tmp_path / "tally_export.xlsx"
    pd.DataFrame(TALLY_ROWS).to_excel(path, header=False, index=False)
    return path


def test_detects_tally_export_and_ignores_generic_sheet():
    assert looks_like_tally(pd.DataFrame(TALLY_ROWS))
    generic = pd.DataFrame([("Revenue", 10), ("Cost of sales", 4), ("Total assets", 20)])
    assert not looks_like_tally(generic)


def test_groups_sharing_a_field_are_summed():
    df = pd.DataFrame(TALLY_ROWS[2:], columns=["label", "FY24", "FY25"])
    series, log = map_tally_groups(df, ["FY24", "FY25"])
    assert series["cogs"] == [850.0, 945.0]  # purchases + direct expenses
    assert series["cash"] == [113.0, 213.0]  # cash-in-hand + bank accounts
    assert series["ebitda"] == [295.0, 360.0]  # sales - cogs - indirect expenses
    assert "opex" not in series
    assert all(item["method"] == "tally_group" for item in log)


def test_tally_upload_balances_and_ties_to_net_profit(tally_xlsx):
    norm = UniversalIngester().ingest_file(str(tally_xlsx))
    assert norm.revenue[-1] == 1560.0
    assert norm.debt[-1] == 200.0
    assert norm.share_capital[-1] == 100.0
    assert norm.total_assets[-1] == pytest.approx(1218.0)
    liab_equity = (
        norm.payables[-1] + norm.debt[-1] + norm.other_liabilities[-1]
        + norm.share_capital[-1] + norm.retained_earnings[-1]
    )
    assert liab_equity == pytest.approx(norm.total_assets[-1])
    derived_pat = norm.ebitda[-1] - norm.depreciation[-1] - norm.interest[-1] - norm.tax[-1]
    assert derived_pat == pytest.approx(norm.pat[-1])
    report = norm.coa_mapping_report
    assert report["source_system"] == "tally"
    assert "Bank Accounts" not in report["unmapped_labels"]


def test_bracketed_negatives_and_dr_cr_suffixes_parse():
    df = pd.DataFrame(
        [("Sales Accounts", "1,200.00 Cr"), ("Purchase Accounts", "(600.00)"),
         ("Sundry Debtors", "300 Dr"), ("Sundry Creditors", "150 Cr"), ("Bank Accounts", "50")],
        columns=["label", "FY25"],
    )
    series, _ = map_tally_groups(df, ["FY25"])
    assert series["revenue"] == [1200.0]
    assert series["cogs"] == [600.0]
    assert series["receivables"] == [300.0]


def test_tally_upload_runs_full_model_with_zero_plug_and_no_formula_errors(tally_xlsx, tmp_path):
    from src.engine.orchestrator import ModelOrchestrator
    from src.exporters.formula_checker import FormulaChecker
    from src.exporters.workbook_compiler import WorkbookCompiler

    norm = UniversalIngester().ingest_file(str(tally_xlsx))
    out = ModelOrchestrator().run(norm, scenarios=["Base", "Bull", "Bear"], n_years=5)
    for scen in ("Base", "Bull", "Bear"):
        model = out[scen]["model_output"]
        for i in range(len(model.periods)):
            assert abs(model.bs_total_assets[i] - model.bs_total_liab_equity[i]) < 1e-4
            assert abs(model.cf_closing_cash[i] - model.bs_cash[i]) < 1e-4

    target = str(tmp_path / "tally_model.xlsx")
    meta = {"name": "Sharma Precision", "standard": norm.standard, "currency": norm.currency,
            "unit": norm.unit, "fy_end_month": norm.fiscal_year_end}
    WorkbookCompiler().compile(out, norm, meta, target)
    scan = FormulaChecker().scan(target)
    assert not scan.has_errors, scan.error_cells
