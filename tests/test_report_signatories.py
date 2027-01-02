"""Who may sign each valuation, as printed in the Word report and on the free DCF calculator.

The laws name different people: only a registered valuer under section 247 of the Companies Act, 2013, but a
chartered accountant, a SEBI-registered merchant banker or a practising cost accountant for unlisted shares
under rule 21 of the FEMA (Non-debt Instruments) Rules, 2019. A report must never ask for the wrong one.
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
from tests.test_word_report import RESULT

OTHER_REPORTS = sorted(set(PURPOSES) - {"companies_act"})


def _paragraphs(purpose_key: str) -> list[str]:
    content = build_word_report(RESULT, purpose=PURPOSES[purpose_key])
    return [p.text for p in Document(io.BytesIO(content)).paragraphs]


def _cover_note(paragraphs: list[str]) -> str:
    return next(text for text in paragraphs if text.startswith("Draft prepared with Parvouch"))


def _signature_lines(paragraphs: list[str]) -> list[str]:
    start = next(i for i, text in enumerate(paragraphs) if text.endswith("declaration and signature"))
    end = next(i for i, text in enumerate(paragraphs) if i > start and text.startswith("Signature: "))
    return paragraphs[start : end + 1]


def _line(lines: list[str], label: str) -> str:
    return next(text for text in lines if text.startswith(f"{label}: "))


def test_companies_act_report_is_signed_by_a_registered_valuer():
    paragraphs = _paragraphs("companies_act")
    signature = _signature_lines(paragraphs)

    assert "signature by the registered valuer" in _cover_note(paragraphs)
    assert _line(signature, "Name of registered valuer")
    assert _line(signature, "Registration number")
    assert "Securities or Financial Assets" in _line(signature, "Asset class of registration")


@pytest.mark.parametrize("key", OTHER_REPORTS)
def test_other_reports_do_not_ask_for_a_registered_valuers_signature(key):
    paragraphs = _paragraphs(key)
    asks = [_cover_note(paragraphs), *_signature_lines(paragraphs)]

    assert not any("registered valuer" in text.lower() for text in asks), asks
    # The conditions are signed as well, so they may not name one either.
    start = next(i for i, text in enumerate(paragraphs) if text.endswith("Assumptions and limiting conditions"))
    assert not any("registered valuer" in text.lower() for text in paragraphs[start:])


@pytest.mark.parametrize("key", sorted(PURPOSES))
def test_every_report_has_a_complete_signature_block(key):
    signature = _signature_lines(_paragraphs(key))

    assert any(text.startswith("Name of ") for text in signature)
    assert any("egistration number" in text for text in signature)
    for label in ("Place", "Date", "Signature"):
        assert _line(signature, label).endswith("]")


def test_fema_signature_block_names_the_permitted_professionals():
    category = _line(_signature_lines(_paragraphs("fema")), "Professional category")

    assert "chartered accountant" in category
    assert "SEBI-registered merchant banker" in category
    assert "practising cost accountant" in category
    assert "for a share swap, only a SEBI-registered merchant banker or an investment banker outside India registered with the host-country regulator" in category


def test_fema_report_says_who_may_certify_and_who_may_not():
    points = " ".join(PURPOSES["fema"].regulatory_points)

    assert "A chartered accountant, a SEBI-registered merchant banker or a practising cost accountant must certify it" in points
    assert "registered valuer may sign only if they also hold one of these qualifications" in points
    assert points in " ".join(_paragraphs("fema"))
    # The wider list must not seem to cover a share swap, which has its own rule.
    assert PURPOSES["fema"].regulatory_points[0].startswith("For unlisted companies, other than in a share swap")


def test_fema_report_gives_the_narrower_rule_for_a_share_swap():
    swap = next(text for text in PURPOSES["fema"].regulatory_points if text.startswith("For a share swap"))

    assert "whatever the size of the transaction" in swap
    assert "SEBI-registered merchant banker" in swap
    assert "an investment banker outside India registered with the host-country regulator" in swap
    assert "accountant" not in swap
    assert any("share swap" in item for item in PURPOSES["fema"].checklist)


def test_old_tax_rule_report_asks_for_a_merchant_banker_when_the_cash_flow_value_counts():
    category = _line(_signature_lines(_paragraphs("rule_11ua")), "Professional category")

    assert "merchant banker" in category
    assert "section 56(2)(viib)" in category


def test_companies_act_report_bars_an_interest_three_years_either_side():
    text = " ".join(_paragraphs("companies_act"))

    assert "three years before the appointment" in text
    assert "three years after the valuation" in text
    declaration = next(item for item in PURPOSES["companies_act"].checklist if item.startswith("Declaration of independence"))
    assert "three years before the appointment" in declaration and "three years after the valuation" in declaration
    # A past interest in that period rules the valuer out. Disclosing it does not cure it.
    assert "disclose any past interest" not in text


def test_companies_act_report_says_who_signs_for_a_firm():
    text = " ".join(_paragraphs("companies_act"))

    assert "only a partner or director who is a registered valuer for that asset class may sign" in text


def test_calculator_names_the_right_professional_for_each_law():
    page = TestClient(app).get("/tools/dcf-calculator").text
    note = next(item for item in re.findall(r"<li>(.*?)</li>", page, re.S) if "regulatory purpose" in item)

    assert "needs a registered valuer or merchant banker" not in note
    assert "a registered valuer under the Companies Act" in note
    assert "a chartered accountant, SEBI-registered merchant banker or practising cost accountant" in note
    assert "for a share swap, only a SEBI-registered merchant banker or an investment banker outside India registered with the host-country regulator" in note
    assert "FEMA" in note
    # Not every rule names a signer: Rule 57, linked just below this note, does not.
    assert "where the law names who must sign" in note
    assert "supporting evidence for every assumption" in note
