"""A value whose growth comes within a point of the discount rate says nothing, so every file leaves its cell blank."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import asdict
from pathlib import Path

import pytest

from financial_engine.core.config import ModelConfiguration
from financial_engine.engine import FinancialEngine
from financial_engine.excel.bank_workbook import build_bank_workbook
from financial_engine.excel.builder import InstitutionalExcelBuilder
from financial_engine.reporting.bank_report import build_bank_report
from financial_engine.reporting.executive_memo import ExecutiveMemoGenerator
from financial_engine.reporting.html_dashboard import HTMLDashboardGenerator
from financial_engine.simulation.sensitivity import build_wacc_growth_sensitivity
from src.engine.upload_sensitivity import sensitivity_table
from src.exporters.adapter import financial_model_to_engine_output
from src.exporters.executive_pack import ExecutivePackCompiler
from tests.excel_eval import Recalculated
from tests.test_bank_valuation import _company, _solve
from tests.test_company_workbooks import DCF, _config

ROOT = Path(__file__).resolve().parent.parent
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
RATE, GROWTH = 0.0395, 0.0058
BLANK = {(0, 3), (0, 4)}  # a 2.0% discount rate against growth of 1.1% and 1.6%


@pytest.fixture(scope="module")
def company():
    """A company in a country with very low interest rates."""
    data = _config().to_dict()
    data["valuation_inputs"].update(risk_free_rate=GROWTH, equity_risk_premium=0.0462, beta=0.75, debt_weight=0.05,
                                    pretax_cost_of_debt=0.0278, terminal_growth_rate=GROWTH)
    model = FinancialEngine(ModelConfiguration.from_dict(data)).solve(mc_iterations=200)
    assert model.wacc == pytest.approx(RATE, abs=0.0005)
    return model


@pytest.fixture(scope="module")
def bank():
    return _solve(_company(beta=0.72), (GROWTH, 0.0462, GROWTH))


def _blank(table) -> set:
    return {(i, j) for i, row in enumerate(table) for j, cell in enumerate(row) if cell in (None, "n/a", "N/A")}


def _same(printed, table) -> None:
    assert _blank(printed) == BLANK
    for i, row in enumerate(table):
        for j, value in enumerate(row):
            assert value is None or printed[i][j] == pytest.approx(value, rel=1e-6)


def test_the_table_is_blank_where_growth_is_within_a_point_of_the_rate(company, bank):
    upload = sensitivity_table([100.0] * 5, RATE, GROWTH, 50.0, 10.0)["matrix"]
    for table in (company.sensitivity.matrix, bank.sensitivity.matrix, upload):
        assert _blank(table) == BLANK


def test_the_main_value_keeps_its_own_cell_however_close_the_rates():
    flows, rate, growth = [100.0] * 5, 0.05, 0.043
    listed = build_wacc_growth_sensitivity(flows, 50.0, 0.0, 10.0, center_wacc=rate, center_growth=growth).matrix
    for table in (listed, sensitivity_table(flows, rate, growth, 50.0, 10.0)["matrix"]):
        assert table[2][2] > 0 and table[2][3] is None and table[2][1] > 0


@pytest.fixture(scope="module")
def workbooks(company, bank, tmp_path_factory):
    """Each workbook's file, the cells of its table, the cells of its two main rates, and the model behind it."""
    folder = tmp_path_factory.mktemp("workbooks")
    engine = InstitutionalExcelBuilder(model=company).build_workbook(str(folder / "engine.xlsx"))
    build_bank_workbook(bank, str(folder / "bank.xlsx"))
    return [
        (engine, [[("DCF", f"{c}{r}") for c in "DEFGH"] for r in range(42, 47)], ("DCF", "C44"), ("DCF", "F41"), company),
        (_compiled(company, folder)["xlsx_path"], [[(DCF, f"{c}{r}") for c in "BCDEF"] for r in range(48, 53)],
         (DCF, "B13"), (DCF, "B29"), company),
        (str(folder / "bank.xlsx"), [[("Sensitivity", f"{c}{r}") for c in "BCDEF"] for r in range(4, 9)],
         ("Inputs", "B7"), ("Inputs", "B8"), bank),
    ]


def test_all_three_workbooks_leave_the_same_cells_blank(workbooks):
    for path, table, _, _, model in workbooks:
        book = Recalculated(path)
        _same([[book.value(*cell) for cell in row] for row in table], model.sensitivity.matrix)


@pytest.mark.parametrize("above", [0.0, 0.002])
def test_a_growth_rate_typed_in_at_or_above_the_discount_rate_leaves_no_errors(workbooks, above):
    for path, table, rate, growth, _ in workbooks:
        book = Recalculated(path, {growth: Recalculated(path).value(*rate) + above})
        assert book.value(*table[2][2]) == "n/a"
        for row in table:
            for cell in row:
                assert book.value(*cell) == "n/a" or book.value(*cell) > 0  # a division by zero raises


def _page(script: str, argument: str) -> list:
    """What the results page's own code prints for the given figures."""
    run = subprocess.run([shutil.which("node"), str(ROOT / "tests" / "js" / script), argument],
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def _page_table(model) -> dict:
    dcf = model.dcf_result
    return {"center_wacc": dcf.wacc, "center_growth": dcf.terminal_growth_rate, "fcff_list": dcf.fcff,
            "year_after_forecast": asdict(dcf.year_after_forecast), "base_debt": dcf.base_debt,
            "base_cash": dcf.base_cash, "shares_outstanding": dcf.shares_outstanding,
            "row_values": model.sensitivity.row_values, "col_values": model.sensitivity.col_values}


@needs_node
def test_the_results_page_leaves_the_same_cells_blank(company, tmp_path):
    saved = tmp_path / "tables.json"
    saved.write_text(json.dumps([_page_table(company)]), encoding="utf-8")
    _same(_page("value_grid.mjs", str(saved))[0], company.sensitivity.matrix)


@needs_node
def test_dragging_the_rate_to_within_a_point_of_growth_gives_no_value(company):
    issued = f"{company.wacc * 100}"
    main, near, back = _page("drag_rate.mjs", json.dumps({"sensitivity": _page_table(company), "rates": [issued, "1.0", issued]}))
    assert main == back and main[1] == f"CHF {company.value_per_share:.2f}"
    assert near[0].startswith("WACC: 1.00% · g: 0.58%") and "too close" in near[0]
    assert near[1:] == ["N/A", "N/A", "N/A"]


def _compiled(model, folder: Path) -> dict:
    return ExecutivePackCompiler().compile_pack(
        engine_output=financial_model_to_engine_output(model), normalized_financials=model.config.to_dict()["historicals"],
        metadata={"name": "Alder Tools AG", "ticker": "ALDR", "currency": "CHF", "unit": "million", "shares_unit": "million"},
        output_dir=str(folder), clean_name="Alder")


def test_every_document_prints_a_blank_cell_as_not_available(company, bank, tmp_path):
    import fitz
    from pptx import Presentation

    memo = ExecutiveMemoGenerator(company).render()
    page = HTMLDashboardGenerator(company).render()
    files = _compiled(company, tmp_path)
    pdf = " ".join(sheet.get_text() for sheet in fitz.open(files["pdf_path"]))
    slides = [[cell.text for cell in row.cells] for slide in Presentation(files["pptx_path"]).slides
              for shape in slide.shapes if shape.has_table for row in shape.table.rows]
    printed = {
        "memo": memo[memo.index("## 4. Sensitivity"):memo.index("## 5.")],
        "dashboard": page[page.index("2-Way Sensitivity"):page.index("The centre cell is the base case")],
        "PDF": pdf[pdf.index("SENSITIVITY MATRIX"):pdf.index("WORKING CAPITAL EFFICIENCY")],
        "slide": " ".join(" ".join(row) for row in slides[next(i for i, row in enumerate(slides) if "TGR" in row[0]):][:6]),
        "bank report": " ".join(" ".join(row) for row in build_bank_report(bank).sensitivity),
    }
    for name, text in printed.items():
        assert len(re.findall(r"n/a", text, re.IGNORECASE)) == len(BLANK), name
