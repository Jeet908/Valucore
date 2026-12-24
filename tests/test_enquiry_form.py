"""The pilot and quote form: anyone can open it, it sends what was typed, and it promises only what is true."""
from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from src.portal import enquiries
from tests.wording import file_text, page_text

ROOT = Path(__file__).resolve().parents[1]
PORTAL = ROOT / "src" / "portal"
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
TYPED = {"company_name": "Apex Advisory", "contact_email": "partner@apex.example",
         "team_size": "6 to 10", "accounting_system": "Tally"}
NOT_TRUE = re.compile(
    r"slack|\b24/7\b|99\.9|\buptime\b|\bsla\b|\bunlimited\b|\bpilot pass\b|\bapproved\b|\brunway\b|\bdedicated\b"
    r"|\bis active\b|\bbusiness day\b|\bwir(?:e|ing)\b|\bpro-?forma\b|\bsovereign\b|\bquant\b|\bcustom sector\b"
    r"|\bfull (?:platform|quota)\b|\bdeal team\b|\bblackstone\b|\bread-only accounting\b|\btrain ai\b", re.I)


@pytest.fixture(scope="module")
def page() -> dict:
    run = subprocess.run([shutil.which("node"), str(ROOT / "tests" / "js" / "enquiry_form.mjs")],
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def _form() -> str:
    source = (PORTAL / "index.html").read_text(encoding="utf-8")
    return source[source.index('id="enterprise-concierge-modal"'):source.index('id="mobile-cta-bar"')]


def _attributes(tag: str) -> dict[str, str]:
    return {name: html.unescape(value) for name, value in re.findall(r'([\w-]+)="([^"]*)"', tag)}


def _field(field_id: str) -> dict[str, str]:
    return _attributes(re.search(rf'<(?:input|select)[^>]*id="{field_id}"[^>]*>', _form()).group(0))


@needs_node
@pytest.mark.parametrize("kind", ["pilot", "quote"])
def test_the_form_sends_what_was_typed(page, kind):
    first = {"pilot": 0, "quote": 1}[kind]
    assert page["sent"][first] == {"url": "/api/v1/enquiries", "method": "POST", "body": {"kind": kind, **TYPED}}


@needs_node
@pytest.mark.parametrize("kind", ["pilot", "quote"])
def test_the_visitor_is_told_it_arrived_and_what_happens_next(page, kind):
    during, after = (page["shown"][kind]["sent"][moment] for moment in ("during", "after"))
    assert during["canSend"] is False and during["message"] == ""
    assert page["shown"][kind]["sent"]["staysOnThePage"] is True
    assert after["form"] is False
    assert "We have your request" in after["message"] and "partner@apex.example" in after["message"]


@needs_node
def test_nothing_is_said_to_be_switched_on(page):
    said = json.dumps(page["shown"], ensure_ascii=False)
    assert not NOT_TRUE.findall(said)
    assert "reply by email" in " ".join(page["shown"]["pilot"]["opened"]["words"])


@needs_node
def test_each_kind_has_its_own_words(page):
    pilot, quote = (" ".join(page["shown"][kind]["opened"]["words"]) for kind in ("pilot", "quote"))
    assert "14 days" in pilot and "Enterprise" not in pilot
    assert "Enterprise" in quote and "pilot" not in quote.lower()


@needs_node
def test_a_request_that_did_not_go_through_says_so_and_keeps_what_was_typed(page):
    shown = page["shown"]
    assert shown["refused"]["message"] == "Too many requests from your network."
    for failure in ("broken", "offline"):
        assert "did not go through" in shown[failure]["message"]
    for failure in ("refused", "broken", "offline"):
        assert shown[failure]["form"] is True and shown[failure]["canSend"] is True
    assert shown["stillTyped"].strip() == "Apex Advisory"


@needs_node
def test_opening_it_again_starts_fresh(page):
    shown = page["shown"]
    assert shown["pilot"]["closed"] is None
    assert shown["again"]["open"] is True and shown["again"]["form"] is True and shown["again"]["message"] == ""


@needs_node
def test_a_click_beside_the_form_closes_it_but_a_click_in_it_does_not(page):
    assert page["shown"]["clickedInside"] == "pilot" and page["shown"]["clickedOutside"] is None


@needs_node
def test_every_button_that_offers_it_opens_it(page):
    assert page["shown"]["atFirst"] is None
    assert page["shown"]["buttons"] == {
        "Book a pilot (main screen)": "pilot", "Book a pilot (menu)": "pilot", "Talk to us (plans)": "quote"}


@needs_node
def test_the_pricing_page_links_straight_to_it(page):
    assert page["shown"]["links"] == {"#quote": "quote", "#pricing": None, "": None}
    assert re.search(r'href="/app#quote"[^>]*>Talk to us<', (PORTAL / "pricing.html").read_text(encoding="utf-8"))
    assert 'quote: "plans"' in (PORTAL / "static" / "app-views.js").read_text(encoding="utf-8")


@pytest.mark.parametrize("field_id, longest", [
    ("ent-company-name", enquiries.LONGEST_NAME), ("ent-contact-email", enquiries.LONGEST_EMAIL)])
def test_the_form_stops_where_the_server_does(field_id, longest):
    field = _field(field_id)
    assert field["maxlength"] == str(longest)
    assert "required" in re.search(rf'<input[^>]*id="{field_id}"[^>]*>', _form()).group(0)


@pytest.mark.parametrize("field_id", ["ent-company-name", "ent-contact-email", "ent-seats-count", "ent-erp-system"])
def test_every_question_is_read_out_with_its_field(field_id):
    assert re.search(rf'<label[^>]*for="{field_id}"[^>]*>[^<]+</label>', _form())


def test_every_answer_offered_is_accepted_by_the_server():
    options = [html.unescape(option) for option in re.findall(r"<option>([^<]+)</option>", _form())]
    assert len(options) >= 8
    for option in options:
        accepted = enquiries.EnquiryRequest(kind="pilot", company_name="Apex", contact_email="a@apex.example",
                                            team_size=option, accounting_system=option)
        assert accepted.team_size == option


@pytest.mark.parametrize("field_id", ["ent-seats-count", "ent-erp-system"])
def test_no_answer_is_given_for_the_visitor(field_id):
    choices = _form().split(f'id="{field_id}"')[1].split("</select>")[0]
    assert re.match(r'[^>]*\brequired\b[^>]*>\s*<option value="">Choose one</option>', choices)


@pytest.mark.parametrize("name", ["static/modules/enquiry.js", "static/modules/billing.js", "enquiries.py", "billing.py"])
def test_the_code_behind_it_makes_no_false_promise(name):
    assert not NOT_TRUE.findall(file_text(PORTAL / name))


def test_the_form_makes_no_false_promise():
    words = page_text(f"<div {_form()}")
    assert not NOT_TRUE.findall(words)
    assert "deleted after 24 hours" in words


def test_reading_the_privacy_notice_does_not_lose_what_was_typed():
    assert '<a href="/privacy" target="_blank" rel="noopener">' in _form()
