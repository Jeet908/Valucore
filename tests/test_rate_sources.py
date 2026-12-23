"""A listed company's rates come from published figures, and every report says which and when."""
from __future__ import annotations

import io
import json
import re
import shutil
import subprocess
from pathlib import Path

import openpyxl
import pytest

from financial_engine.benchmarks.market_inputs import market_inputs
from financial_engine.core.config import ModelConfiguration
from financial_engine.core.types import ScenarioType
from financial_engine.engine import FinancialEngine
from financial_engine.simulation.scenarios import create_scenario_configurations
from src.exporters.adapter import financial_model_to_engine_output
from src.ingestion.live_web_scraper import DOMAIN_CATALOG, LiveWebScraper, split_filing
from src.portal.word_report import build_word_report
from src.workers import tasks
from tests.test_live_data_fallback import _real, _run_job, _scraper

ROOT = Path(__file__).resolve().parent.parent


def _settings(currency="USD", **changes):
    return LiveWebScraper()._build_engine_config({**_real(), "currency": currency, **changes})


def _solve(settings, **options):
    return FinancialEngine(ModelConfiguration.from_dict(json.loads(json.dumps(settings)))).solve(**options)


def _plain(text):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text)).replace("&#x27;", "'").replace("&amp;", "&")


# ── The rates in use ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("currency", ["USD", "INR", "CHF", "BRL"])
def test_a_company_is_valued_on_the_published_rates_of_its_currency(currency):
    settings, published = _settings(currency), market_inputs(currency)
    used = settings["valuation_inputs"]
    assert used["risk_free_rate"] == published.risk_free_rate
    assert used["equity_risk_premium"] == published.equity_risk_premium
    assert used["terminal_growth_rate"] == published.long_run_growth
    assert settings["metadata"]["notes"][:3] == list(published.notes[:3])


def test_the_margin_on_debt_and_the_exit_multiple_are_said_to_be_our_own_assumptions():
    settings = _settings()
    inputs, (debt, multiple) = settings["valuation_inputs"], settings["metadata"]["notes"][-2:]
    assert debt.startswith(f"Cost of debt {inputs['pretax_cost_of_debt']:.2%}")
    assert multiple.startswith(f"Exit multiple {inputs['exit_multiple_ev_ebitda']:.1f}x EBITDA")
    assert all("our assumption, not a published figure" in note for note in (debt, multiple))


def test_a_bank_is_valued_on_the_same_rates_without_a_cost_of_debt(tmp_path):
    _, _, path = _scraper(tmp_path).discover_and_extract(entity_id="US:JPM")
    settings, published = json.loads(Path(path).read_text(encoding="utf-8")), market_inputs("USD")
    assert settings["valuation_inputs"]["risk_free_rate"] == published.risk_free_rate
    assert settings["metadata"]["notes"] == list(published.notes)


def test_a_company_in_a_currency_without_published_rates_is_refused_and_not_charged(monkeypatch, tmp_path):
    company = {**_real(), "historicals": split_filing(_real()["historicals"]), "ticker": "NPN.JO",
               "currency": "ZAR", "currency_unit": "ZAR billion"}
    monkeypatch.setattr(LiveWebScraper, "_extract_live_company", staticmethod(lambda candidate: dict(company)))
    assert _run_job(tmp_path, ticker="NPN.JO") == ("failed", "rates_not_published", 0, 0)
    message = tasks.JOB_ERROR_GUIDANCE["rates_not_published"]
    assert "no published interest rate" in message and "few minutes" not in message


def test_every_company_offered_is_in_a_currency_with_published_rates():
    from src.datalake.catalog_store import institutional_catalog

    listed = institutional_catalog.query(limit=10_000)["items"]
    offered = {c["currency"] for c in listed} | {c["currency"] for group in DOMAIN_CATALOG.values() for c in group}
    assert len(listed) == institutional_catalog.count() and len(offered) > 10
    for currency in offered:
        assert market_inputs(currency).risk_free_rate > 0


def test_the_sources_stay_with_the_settings_in_every_scenario():
    config = ModelConfiguration.from_dict(_settings())
    assert config.metadata.notes == _settings()["metadata"]["notes"]
    for scenario in create_scenario_configurations(config).values():
        assert scenario.metadata.notes == config.metadata.notes


# ── Rates far below US ones ──────────────────────────────────────────────────

def test_the_pessimistic_case_never_grows_faster_than_the_main_case():
    settings = _settings("CHF")
    settings["valuation_inputs"]["terminal_growth_rate"] = 0.0058
    settings["assumptions"]["revenue_growth"] = [0.03, 0.02, 0.015, 0.01, 0.0058]
    cases = create_scenario_configurations(ModelConfiguration.from_dict(settings))
    main, low = cases[ScenarioType.BASE], cases[ScenarioType.BEAR]
    assert low.valuation_inputs.terminal_growth_rate == pytest.approx(0.0008)
    assert all(a <= b for a, b in zip(low.assumptions.revenue_growth, main.assumptions.revenue_growth))

    printed = financial_model_to_engine_output(_solve(settings, run_mc=False))
    for part in ("dcf", "dcf_results"):
        assert printed["Bear"][part]["terminal_growth_rate"] == pytest.approx(0.0008)
    assert printed["Bear"]["drivers"].terminal_growth_rate == pytest.approx(0.0008)


def test_the_simulation_is_centred_on_the_value_when_rates_are_low():
    settings = _settings("CHF")
    settings["valuation_inputs"].update(risk_free_rate=0.0058, equity_risk_premium=0.0462, beta=0.75, debt_weight=0.05,
                                        pretax_cost_of_debt=0.0278, terminal_growth_rate=0.0058)
    model = _solve(settings, run_mc=True, mc_iterations=4000)
    assert model.wacc < 0.04
    assert model.monte_carlo.median_price == pytest.approx(model.value_per_share, rel=0.03)


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_the_page_sliders_can_show_every_rate_and_move_both_ways():
    rates = [(0.039, 0.0058), (0.0929, 0.0373), (0.21, 0.0553), (0.12, 0.07), (0.035, 0.0)]
    run = subprocess.run([shutil.which("node"), str(ROOT / "tests" / "js" / "rate_sliders.mjs"), json.dumps(rates)],
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    for (rate, growth), shown in zip(rates, json.loads(run.stdout)):
        for slider, value in (("wacc", rate * 100), ("growth", growth * 100)):
            assert float(shown[slider]["min"]) < value < float(shown[slider]["max"]), (slider, value)
            assert float(shown[slider]["value"]) == pytest.approx(value, abs=0.051)


# ── What the reader is told ──────────────────────────────────────────────────

def _job_result(tmp_path, **company):
    from src.portal.database import Job, SessionLocal

    assert _run_job(tmp_path, **company)[:2] == ("succeeded", None)
    with SessionLocal() as db:
        job = db.query(Job).filter_by(workspace_path=str(tmp_path)).one()
        return job.result_json if isinstance(job.result_json, dict) else json.loads(job.result_json)


def _file_texts(files):
    import fitz
    from pptx import Presentation

    texts = {key: open(files[key], encoding="utf-8").read()
             for key in ("dashboard_html", "investment_memo_md", "valuation_output_json")}
    texts["valuation_output_json"] = " ".join(json.loads(texts["valuation_output_json"])["metadata"]["notes"])
    texts["pdf_tearsheet"] = " ".join(page.get_text() for page in fitz.open(files["pdf_tearsheet"]))
    texts["pptx_pitchbook"] = " ".join(shape.text_frame.text for slide in Presentation(files["pptx_pitchbook"]).slides
                                       for shape in slide.shapes if shape.has_text_frame)
    for key in ("xlsx_model", "engine_model_xlsx"):
        cells = (cell.value for sheet in openpyxl.load_workbook(files[key]) for row in sheet.iter_rows() for cell in row)
        texts[key] = " ".join(str(value) for value in cells if value is not None)
    return {key: _plain(text) for key, text in texts.items()}


@pytest.mark.parametrize("company, currency", [({"ticker": "NVDA"}, "USD"), ({"entity_id": "US:JPM"}, "USD"),
                                               ({"ticker": "BEL.NS"}, "INR")])
def test_the_website_and_every_file_say_where_the_rates_came_from(tmp_path, company, currency):
    result = _job_result(tmp_path, **company)
    notes = result["model_notes"]
    assert notes[:3] == list(market_inputs(currency).notes[:3])
    word = io.BytesIO(build_word_report(result))
    from docx import Document

    texts = {**_file_texts(result["_private_files"]), "word": " ".join(p.text for p in Document(word).paragraphs)}
    for name, text in texts.items():
        for note in notes:
            assert _plain(note) in text, (name, note)
    assert "10-Year Benchmark" not in texts["investment_memo_md"]
    assert "Standard rate" not in texts["xlsx_model"] and "Standard premium" not in texts["xlsx_model"]


def test_the_website_saves_a_blank_cell_as_blank(monkeypatch, tmp_path):
    """Saved as 0.00 it would read as a company worth nothing."""
    company = {**_real(), "historicals": split_filing(_real()["historicals"]), "ticker": "NESN.SW",
               "currency": "CHF", "currency_unit": "CHF billion", "beta": 0.6}
    monkeypatch.setattr(LiveWebScraper, "_extract_live_company", staticmethod(lambda candidate: dict(company)))
    table = _job_result(tmp_path, ticker="NESN.SW")["sensitivity"]
    cells = {rate - growth: value for rate, row in zip(table["row_values"], table["matrix"])
             for growth, value in zip(table["col_values"], row)}
    assert min(cells) < 0.0095
    for gap, value in cells.items():
        if abs(gap - 0.01) > 0.0005:  # the saved rates are rounded
            assert value is None if gap < 0.01 else value > 0


def test_a_result_without_sources_does_not_claim_any():
    from docx import Document

    def conditions(result):
        return " ".join(p.text for p in Document(io.BytesIO(build_word_report(result))).paragraphs)

    company = {"company": {"name": "A Company", "currency": "USD"}}
    old, new = conditions(company), conditions({**company, "model_notes": ["Risk-free rate 4.75%: ..."]})
    assert "does not record where the risk-free rate" in old and "says where the risk-free rate" not in old
    assert "says where the risk-free rate" in new and "does not record" not in new
    assert "sources available on the date the model was run" not in old + new


def test_the_assumptions_slide_prints_the_growth_each_scenario_uses(tmp_path):
    from pptx import Presentation

    result = _job_result(tmp_path, ticker="NVDA")
    rows = [[cell.text for cell in row.cells] for slide in Presentation(result["_private_files"]["pptx_pitchbook"]).slides
            for shape in slide.shapes if shape.has_table for row in shape.table.rows]
    growth = market_inputs("USD").long_run_growth * 100
    assert ["Long-run growth", f"{growth - 0.5:.1f}%", f"{growth:.1f}%", f"{growth + 0.5:.1f}%"] in rows
