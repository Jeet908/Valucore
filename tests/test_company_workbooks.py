"""Company Excel downloads: they open, name the company, and give the value the engine issued."""
from __future__ import annotations

import json
from pathlib import Path

import openpyxl
import pytest

from financial_engine.audit.provenance import build_provenance_ledger
from financial_engine.core.config import ModelConfiguration
from financial_engine.engine import FinancialEngine
from financial_engine.excel.builder import InstitutionalExcelBuilder
from src.engine.orchestrator import ModelOrchestrator
from src.exporters.adapter import financial_model_to_engine_output
from src.exporters.formula_checker import FormulaChecker
from src.exporters.workbook_compiler import WorkbookCompiler
from tests.excel_eval import Recalculated

FIXTURES = Path(__file__).parent / "fixtures"
SUMMARY, BALANCE, DCF = "01_Exec_Summary", "04_Balance_Sheet", "07_DCF_&_Sensitivity"
SCENARIOS = {1: "Base", 2: "Bull", 3: "Bear"}


def _config(n_hist: int = 3) -> ModelConfiguration:
    """A company whose yearly rates all differ, so using one average rate would show."""
    data = ModelConfiguration().to_dict()
    data["metadata"].update(name="Alder Tools AG", ticker="ALDR", currency="CHF", currency_unit="CHF million",
                            shares_unit="million", description="Made-up company for tests",
                            historical_years=["FY22A", "FY23A", "FY24A", "FY25A"][-n_hist:])
    owed = [30.0, 36.0, 41.0]  # not debt or supplier bills
    data["historicals"].update(
        other_liabilities=owed, net_fixed_assets=[n + o for n, o in zip(data["historicals"]["net_fixed_assets"], owed)])
    data["assumptions"]["other_liabilities_follow_revenue"] = n_hist == 4  # held flat in the three-year case
    if n_hist == 4:
        data["historicals"] = {k: [v[0] * 0.9, *v] for k, v in data["historicals"].items()}
    data["assumptions"].update(
        employee_pct_revenue=[0.0] * 5, other_opex_pct_revenue=[0.21, 0.2, 0.19, 0.18, 0.17],
        tax_rate=[0.2, 0.21, 0.22, 0.23, 0.24], capex_pct_revenue=[0.07, 0.06, 0.05, 0.045, 0.04],
        receivable_days=[45, 44, 43, 42, 41], interest_rate=[0.05, 0.05, 0.04, 0.04, 0.03],
    )
    return ModelConfiguration.from_dict(data)


def _pack(engine_output, financials, path: Path) -> str:
    return WorkbookCompiler().compile(engine_output, financials, {"name": "Alder Tools AG", "currency": "CHF", "unit": "million"},
                                      str(path))


def _check_pack(path: str, engine_output) -> None:
    """Every scenario recalculates to its issued value, and the balance sheet balances."""
    assert not FormulaChecker().scan(path).has_errors
    for number, name in SCENARIOS.items():
        book = Recalculated(path, {(SUMMARY, "B2"): number})
        assert book.calculate_all() > 300
        issued = engine_output[name]["dcf_results"]
        assert book.value(DCF, "B40") == pytest.approx(issued["enterprise_value"], rel=1e-9)
        assert book.value(DCF, "B44") == pytest.approx(issued["price_per_share"], rel=1e-9)
        assert [book.value(SUMMARY, ref) for ref in ("B18", "C18", "D18")] == [0, 0, 0]
        output = engine_output[name]["model_output"]
        first = len(engine_output["Base"]["income_statement"]["revenue"]) - len(output.periods) + 2
        for c in range(first, first + len(output.periods)):
            for sheet, row in ((BALANCE, 21), ("05_Cash_Flow", 24)):
                assert book.value(sheet, openpyxl.utils.get_column_letter(c) + str(row)) == 0


@pytest.mark.parametrize("n_hist", [3, 4])
def test_listed_company_pack_recalculates_to_every_issued_value(tmp_path, n_hist):
    model = FinancialEngine(_config(n_hist)).solve(mc_iterations=50)
    output = financial_model_to_engine_output(model)
    path = _pack(output, model.config.to_dict()["historicals"], tmp_path / "pack.xlsx")
    _check_pack(path, output)

    book = Recalculated(path)
    for i, row in enumerate(model.sensitivity.matrix):
        for j, expected in enumerate(row):
            assert book.value(DCF, f"{'BCDEF'[j]}{48 + i}") == pytest.approx(expected, rel=1e-9)


@pytest.mark.parametrize("fixture", ["ind_as_fixture", "gaap_fixture", "startup_fixture"])
def test_uploaded_accounts_pack_recalculates_to_every_issued_value(tmp_path, fixture):
    data = json.loads((FIXTURES / f"{fixture}.json").read_text(encoding="utf-8"))
    output = ModelOrchestrator().run(data)
    _check_pack(_pack(output, data, tmp_path / "pack.xlsx"), output)


def test_a_rate_set_by_the_valuer_is_used_in_the_workbook(tmp_path):
    data = json.loads((FIXTURES / "ind_as_fixture.json").read_text(encoding="utf-8"))
    output = ModelOrchestrator().run(data, assumption_overrides=[
        {"field": "discount_rate", "value_pct": 14.5, "reason": "Small unlisted company premium"},
        {"field": "terminal_growth", "value_pct": 3.0, "reason": "Below long-run nominal growth"},
    ])
    path = _pack(output, data, tmp_path / "pack.xlsx")
    _check_pack(path, output)
    assert Recalculated(path).value(DCF, "B13") == pytest.approx(0.145)


@pytest.mark.parametrize("n_hist", [3, 4])
def test_engine_workbook_is_the_companys_own(tmp_path, n_hist):
    model = FinancialEngine(_config(n_hist)).solve(run_mc=False)
    path = InstitutionalExcelBuilder(model=model).build_workbook(str(tmp_path / "engine.xlsx"))
    assert not FormulaChecker().scan(path).has_errors

    book = Recalculated(path)
    book.calculate_all()
    assert book.value("DCF", "C37") == pytest.approx(model.value_per_share, rel=1e-9)
    assert book.value("Checks", "C5") == "OK"
    for i, row in enumerate(model.sensitivity.matrix):
        for j, expected in enumerate(row):
            assert book.value("DCF", f"{'DEFGH'[j]}{42 + i}") == pytest.approx(expected, rel=1e-9)
    texts = [str(c.value) for ws in book.book for row in ws.iter_rows() for c in row if c.value is not None]
    assert any("Alder Tools AG" in t for t in texts)
    assert not any(word in t for t in texts for word in ("Kaveri", "crore", "(Rs)"))


def test_engine_workbook_of_a_company_with_no_cost_of_sales_has_no_errors(tmp_path):
    data = _config().to_dict()
    data["historicals"]["cogs"] = [0.0] * 3
    data["assumptions"]["cogs_pct_revenue"] = [0.0] * 5
    model = FinancialEngine(ModelConfiguration.from_dict(data)).solve(run_mc=False)
    book = Recalculated(InstitutionalExcelBuilder(model=model).build_workbook(str(tmp_path / "engine.xlsx")))
    book.calculate_all()  # a division by zero raises
    assert book.value("DCF", "C37") == pytest.approx(model.value_per_share, rel=1e-9)


def test_formula_check_finds_words_written_as_formulas(tmp_path):
    book = openpyxl.Workbook()
    book.active["A1"], book.active["A2"] = "=Revenue-COGS", "=SUM(B1:B3)+'Sheet'!$B$2"
    book.save(tmp_path / "bad.xlsx")
    assert [cell for _, cell, _ in FormulaChecker().scan(str(tmp_path / "bad.xlsx")).error_cells] == ["A1"]


def test_ledger_records_supplied_figures_and_never_fills_in_others():
    chain = build_provenance_ledger("J", "x", {}, {"bs_total_assets": 912.5, "cf_operating": 77.0})
    assert {n.output_metric: n.value for n in chain.lineage_nodes} == {"Total_Assets": 912.5, "Operating_Cash_Flow": 77.0}
    assert build_provenance_ledger("J", "x", {}, {"provider": "tally"}).lineage_nodes == []
