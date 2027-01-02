"""Rule 57 of the Income-tax Rules, 2026 in the Word report, the app and the free calculator.

From 1 April 2026 it replaces Rule 11UA. For unquoted equity shares it gives one method, the net
asset formula, so a discounted cash flow value must never be shown as the value under the rule.
Text checked on the Income Tax Department's site (rules 56, 57 and 11UA; sections 79 and 92).
"""
from __future__ import annotations

import io
import re

import pytest
from docx import Document
from fastapi.testclient import TestClient

from app import app
from src.portal.report_purposes import PURPOSES
from src.portal.word_report import build_word_report
from tests.test_word_report import RESULT, _seed

FORMULA = "(A + B + C + D − L) × PV ÷ PE"
CALCULATOR = "/tools/rule-11ua-calculator"
PAGES_WITH_CALCULATOR_LINK = (
    "/", "/app", "/pricing", "/verify", CALCULATOR, "/tools/dcf-calculator", "/terms", "/privacy", "/about", "/contact", "/refunds",
)


def _paragraphs(purpose_key: str, result: dict = RESULT) -> list[str]:
    content = build_word_report(result, purpose=PURPOSES[purpose_key])
    return [p.text for p in Document(io.BytesIO(content)).paragraphs]


def _position(paragraphs: list[str], needle: str) -> int:
    return next(i for i, text in enumerate(paragraphs) if needle in text)


def test_report_names_the_current_rule_and_sections():
    text = "\n".join(_paragraphs("rule_57"))

    assert "Valuation Report under Rule 57 of the Income-tax Rules, 2026" in text
    assert "on or after 1 April 2026" in text
    assert "section 92" in text and "section 79" in text and "section 26(2)(j)" in text
    assert "the audited balance sheet drawn up on the valuation date (Rule 56)" in text


def test_report_leaves_the_value_under_the_rule_for_the_valuer():
    paragraphs = _paragraphs("rule_57")
    start = _position(paragraphs, "Fair market value under Rule 57")
    section = paragraphs[start:_position(paragraphs, "Income approach value (comparison only)")]

    assert any(FORMULA in text for text in section)
    for term in ("A", "B", "C", "D", "L", "PV", "PE"):
        line = next(text for text in section if text.startswith(f"{term}: "))
        assert line.endswith("[amount]"), line
    assert any(text.startswith("Fair market value per equity share") and text.endswith("]") for text in section)
    # Depreciation reserves stay in the liabilities: leaving them out would overstate the value.
    liabilities = next(text for text in section if text.startswith("L: "))
    assert "reserves and surplus other than those set apart towards depreciation" in liabilities


def test_report_marks_the_model_value_as_comparison_only():
    paragraphs = _paragraphs("rule_57")

    assert not any(text.endswith("Summary of value") for text in paragraphs)
    heading = _position(paragraphs, "Income approach value (comparison only)")
    assert "not the fair market value under Rule 57" in paragraphs[heading + 1]
    # The method section says so too, before it describes the discounted cash flow.
    method = _position(paragraphs, "Method set by the rule")
    assert method < _position(paragraphs, "Income approach: discounted cash flow")


def test_bank_report_does_not_mention_a_discounted_cash_flow_it_never_used():
    bank = {**RESULT, "bank_valuation": {"cost_of_equity_pct": 12.0, "implied_pb": 1.4, "low_value_per_share": 90.0, "high_value_per_share": 130.0}}
    paragraphs = _paragraphs("rule_57", bank)

    assert _position(paragraphs, "Income approach value (comparison only)")
    mentions = [text for text in paragraphs if "discounted cash flow" in text.lower()]
    assert all("no discounted cash flow option" in text for text in mentions), mentions


def test_no_model_figure_in_the_report_can_be_read_as_the_value_under_the_rule():
    content = build_word_report(RESULT, purpose=PURPOSES["rule_57"])
    doc = Document(io.BytesIO(content))
    labels = [row.cells[0].text for table in doc.tables for row in table.rows]
    paragraphs = [p.text for p in doc.paragraphs]

    assert "Income approach value per share" in labels and "Value per share" not in labels
    assert any(text.endswith("Range of income approach value (comparison only)") for text in paragraphs)
    assert not any(text.endswith("Range of value") for text in paragraphs)
    # The rule leaves no choice of approach, so nothing may invite the valuer to weight one in.
    assert not any("weights applied" in text for text in paragraphs)


@pytest.mark.parametrize("key", ["general", "fema", "companies_act", "rule_11ua"])
def test_other_reports_keep_their_summary_of_value(key):
    paragraphs = _paragraphs(key)

    assert any(text.endswith("Summary of value") for text in paragraphs)
    assert any(text.endswith("Range of value") for text in paragraphs)
    assert any("weights applied" in text for text in paragraphs)
    assert not any("comparison only" in text or "Fair market value under Rule 57" in text for text in paragraphs)


def test_old_rule_report_warns_beside_the_figures_when_they_do_not_count():
    paragraphs = _paragraphs("rule_11ua")
    heading = _position(paragraphs, "Summary of value")

    assert "not the fair market value under Rule 11UA" in paragraphs[heading + 1]
    assert "section 56(2)(viib)" in paragraphs[heading + 1]


def test_old_rule_is_offered_for_earlier_dates_and_limits_the_cash_flow_method():
    text = "\n".join(_paragraphs("rule_11ua"))

    assert "before 1 April 2026" in text
    assert "use Rule 57 of the Income-tax Rules, 2026" in text
    assert "only for shares issued under section 56(2)(viib)" in text
    assert "merchant banker" in text
    assert FORMULA in text


def test_app_offers_exactly_the_known_report_types_with_the_same_names():
    page = TestClient(app).get("/app").text
    select = re.search(r'<select id="docx-purpose".*?</select>', page, re.S).group(0)
    options = dict(re.findall(r'<option value="(\w+)">([^<]+)</option>', select))

    assert options == {key: purpose.label for key, purpose in PURPOSES.items()}
    assert options["rule_57"] == "Income-tax: Rule 57 (from 1 April 2026)"
    assert options["rule_11ua"] == "Income-tax: Rule 11UA (before 1 April 2026)"


@pytest.mark.parametrize("key", sorted(PURPOSES))
def test_every_report_type_can_be_downloaded(key):
    job_id, secret = _seed(f"tenant-{key}-{id(key)}")

    response = TestClient(app).get(f"/api/v1/jobs/{job_id}/report.docx?purpose={key}", headers={"X-API-Key": secret})

    assert response.status_code == 200
    titles = [p.text for p in Document(io.BytesIO(response.content)).paragraphs]
    assert PURPOSES[key].title in titles


def test_rule_57_download_is_named_after_the_rule():
    job_id, secret = _seed("tenant-rule-57-name")

    response = TestClient(app).get(f"/api/v1/jobs/{job_id}/report.docx?purpose=rule_57", headers={"X-API-Key": secret})

    assert "KAVERI_RULE_57_Valuation_Report_DRAFT.docx" in response.headers["content-disposition"]


def test_calculator_page_says_which_rule_applies_when():
    page = TestClient(app).get(CALCULATOR).text

    assert "Rule 57 of the Income-tax Rules, 2026" in page
    assert "sections 92 and 79 of the Income-tax Act, 2025" in page
    assert "before 1 April 2026" in page and "Rule 11UA(1)(c)(b)" in page
    assert "no discounted cash flow option" in page
    assert "drawn up on the valuation date" in page
    assert FORMULA in page


@pytest.mark.parametrize("path", PAGES_WITH_CALCULATOR_LINK)
def test_links_name_the_current_rule(path):
    links = re.findall(rf'<a href="{CALCULATOR}"[^>]*>([^<]+)</a>', TestClient(app).get(path).text)

    assert links, f"{path} has no link to the calculator"
    assert all("Rule 57" in text for text in links), links
