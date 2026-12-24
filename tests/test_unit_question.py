"""The question on the upload page: which unit are the amounts in?"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from src.ingestion.units import CHOICES

ROOT = Path(__file__).resolve().parents[1]
PORTAL = ROOT / "src" / "portal"


@pytest.fixture(scope="module")
def page() -> dict:
    if shutil.which("node") is None:
        pytest.skip("Node.js is not installed")
    run = subprocess.run([shutil.which("node"), str(ROOT / "tests" / "js" / "unit_question.mjs")],
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def test_nothing_is_asked_until_the_site_needs_to_know(page):
    assert page["at first"]["open"] is False
    problem = page["another problem"]
    assert (problem["open"], problem["error"]) == (False, "File processing failed: This file is damaged.")


def test_the_question_takes_the_place_of_an_error(page):
    asked = page["asked"]
    assert (asked["open"], asked["working"], asked["error"]) == (True, False, "")
    assert asked["focused"] == "unit-question-title", "the keyboard and a screen reader follow"


def test_the_question_shows_what_each_unit_would_make_of_the_sales(page):
    asked = page["asked"]
    assert asked["reason"] == ('"tally.csv" does not clearly say what unit its amounts are in. '
                               "Its latest sales figure is 15,60,00,000.")
    assert asked["options"] == [
        ["full", "Full amounts", "Sales of \u20b915.6 crore"],
        ["thousands", "Thousands", "Sales of \u20b915,600 crore"],
        ["lakhs", "Lakhs", "Sales of \u20b915.6 lakh crore"],
        ["millions", "Millions", "Sales of \u20b9156 lakh crore"],
        ["crores", "Crores", "Sales of \u20b91,560 lakh crore"],
        ["billions", "Billions", "Sales of \u20b91,56,000 lakh crore"],
    ]
    assert asked["chosen"] == page["asked again"]["chosen"] == [], "nothing is picked for the visitor"


def test_the_choices_are_the_ones_the_site_accepts(page):
    assert {option[0] for option in page["asked"]["options"]} == set(CHOICES)


def test_a_currency_the_file_does_not_name_can_be_changed(page):
    assert page["asked"]["currency"] == {"asked": True, "value": "INR"}
    dollars = page["in dollars"]
    assert [option[0] for option in dollars["options"]] == ["full", "thousands", "millions", "billions"], \
        "lakhs and crores are Indian"
    assert dollars["reason"].endswith("Its latest sales figure is 156,000,000."), "with the commas of that currency"
    assert dollars["options"][0][2] == "Sales of $156 million"
    assert dollars["chosen"] == [], "a choice that is no longer offered is not kept"
    assert page["same choice"] == ["full"], "any other choice is"


def test_running_without_a_choice_sends_nothing(page):
    assert page["no choice"] == {"open": True, "sent": 1}


def test_the_answer_is_sent_with_the_file(page):
    first, second = page["sent"][:2]
    assert first == {"file": "tally.csv"}
    assert second == {"file": "tally.csv", "unit": "full", "currency": "INR"}
    assert page["answered"]["open"] is False


def test_a_currency_the_file_names_is_not_asked_again(page):
    asked = page["currency named"]
    assert (asked["open"], asked["currency"]["asked"]) == (True, False)
    assert asked["reason"].endswith("Its latest sales figure is 5,400.25.")
    assert asked["options"][2] == ["millions", "Millions", "Sales of $5.4 billion"]
    assert page["sent"][3] == {"file": "tally.csv", "unit": "millions"}


def test_cancelling_sends_nothing(page):
    assert page["cancelled"] == {"open": False, "sent": 0, "focused": "dropzone"}


def test_the_question_stays_until_another_run_starts(page):
    refused = page["unsupported file"]
    assert refused["open"] is True and "Unsupported file format" in refused["error"]
    assert page["another file"] == {"open": False, "sent": ["other.csv"]}


def test_the_form_is_labelled_and_starts_hidden():
    source = (PORTAL / "index.html").read_text(encoding="utf-8")
    form = re.search(r'<form id="unit-question".*?</form>', source, re.S).group(0)
    assert re.match(r'<form [^>]*aria-labelledby="unit-question-title"[^>]*\shidden', form)
    assert '<label for="unit-currency"' in form and "<legend" in form
    assert {"INR", "USD"} <= set(re.findall(r'<option value="([A-Z]{3})"', form)), "the two the site may assume"
    assert "style=" not in form


def test_the_bar_of_a_phone_is_out_of_the_way_while_the_question_is_open():
    """Its Run Valuation button values a listed company, not the file, and would stand just below the choices."""
    css = (PORTAL / "static" / "ledger-app.css").read_text(encoding="utf-8")
    assert "body:has(#unit-question:not([hidden])) #mobile-cta-bar { display: none !important; }" in css
