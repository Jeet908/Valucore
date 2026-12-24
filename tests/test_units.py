"""Which unit a file's amounts are in: read when the file says so, never guessed."""
from __future__ import annotations

from pathlib import Path

import fitz
import pandas as pd
import pytest
from openpyxl import Workbook

from src.ingestion.detector import StandardDetector
from src.ingestion.ingester import UniversalIngester
from src.ingestion.units import CHOICES, FULL_AMOUNTS, MULTIPLIERS, unit_in_field

TALLY = [["Sales Accounts", "156000000"], ["Secured Loans", "12000000"], ["Sundry Debtors", "4000000"]]
NOT_ABOUT_THE_AMOUNTS = [
    "Share capital (10 crore shares of Re 1)", "Order book of Rs 40 crore", "Term loan of 5 million USD",
    "Bio Tech Pvt Ltd", "Minneapolis, MN", "Loan from Million Minds LLP", "Investment in Million Minds LLP",
    "Cost per thousand tonnes", "Output in thousands of units", "Shares outstanding (in millions)",
    "Monthly active users (millions)", "Revenue (LAC)", "Rent paid to Rs. M/s Sharma", "Closing balance 5,000.00 Cr",
    "Amount in Rs.", "Amount Rs. Cr", "Full amounts payable within a year",
]
STATEMENT = [["Particulars", "FY24", "FY25"], ["Revenue", "1380", "1560"], ["Total assets", "1021", "1218"]]


def _read(head: str, *more_rows: str) -> dict:
    accounts = pd.DataFrame([*TALLY, *([label, "1"] for label in more_rows)], columns=[head, "FY25"])
    return StandardDetector().detect_currency_unit(accounts)


@pytest.mark.parametrize(("head", "unit"), [
    ("Particulars (Rs in lakhs)", "Lakhs"),
    ("Particulars (Rs. in Lacs)", "Lakhs"),
    ("Particulars (\u20b9 Lakh)", "Lakhs"),
    ("2024-25 (Rs. in lakhs)", "Lakhs"),
    ("Particulars (Lakhs)", "Lakhs"),
    ("Unit: Lakhs", "Lakhs"),
    ("Rs. (in crores)", "Crores"),
    ("INR (Crores)", "Crores"),
    ("Particulars (\u20b9 in Cr.)", "Crores"),
    ("Figures in Rs. Cr", "Crores"),
    ("Crores of rupees", "Crores"),
    ("Figures in crore unless otherwise stated", "Crores"),
    ("USD millions", "Millions"),
    ("USD mn", "Millions"),
    ("US$m", "Millions"),
    ("\u00a3m", "Millions"),
    ("Currency: USD | Scale: Millions", "Millions"),
    ("Amounts in millions, except per share data", "Millions"),
    ("In millions, except number of shares, which are reflected in thousands, and per-share amounts", "Millions"),
    ("CHF bn", "Billions"),
    ("Rs. '000", "Thousands"),
    ("\u00a3\u2019000", "Thousands"),
    ("US$000s", "Thousands"),
    ("$ in thousands", "Thousands"),
    ("Thousands of U.S. dollars", "Thousands"),
    ("Particulars (INR, full amounts)", FULL_AMOUNTS),
    ("Unit: Full amounts", FULL_AMOUNTS),
])
def test_a_unit_the_file_states_is_read(head, unit):
    read = _read(head, *NOT_ABOUT_THE_AMOUNTS)
    assert (read["unit"], read["multiplier"]) == (unit, MULTIPLIERS[unit])


@pytest.mark.parametrize("label", NOT_ABOUT_THE_AMOUNTS)
def test_other_words_are_not_taken_for_the_unit(label):
    read = _read("Particulars", label)
    assert (read["unit"], read["multiplier"]) == (None, None)


def test_a_file_that_names_two_units_has_not_said_which_one_it_is():
    assert _read("Particulars (Rs in lakhs)", "Revenue (Rs in crores)")["unit"] is None


def _pdf(path: Path, line: str) -> None:
    """A page as accounts are usually printed: the line stands above a ruled table, not in it."""
    with fitz.open() as document:
        page = document.new_page()
        page.insert_textbox(fitz.Rect(60, 60, 330, 110), f"Balance Sheet as at 31st March 2025\n{line}", fontsize=9)
        for r, row in enumerate(STATEMENT):
            for x, text in zip((60, 220, 380), row):
                page.draw_rect(fitz.Rect(x, 120 + 24 * r, x + 160, 144 + 24 * r))
                page.insert_text((x + 4, 136 + 24 * r), text, fontsize=9)
        document.save(path)


def _sheet(path: Path, note: str) -> None:
    book = Workbook()
    for row in [*STATEMENT, [note]]:
        book.active.append(row)
    book.save(path)


@pytest.mark.parametrize(("name", "write", "line"), [
    ("accounts.pdf", _pdf, "(Rs in lakhs)"),
    ("accounts.pdf", _pdf, "(All amounts are in Indian Rupees and are given in Rs in lakhs, unless stated otherwise)"),
    ("accounts.xlsx", _sheet, "Note: figures are in Rs lakhs"),
    ("accounts.xlsx", _sheet, "* All amounts in lakhs"),
], ids=["above a PDF table", "over two lines", "in a note", "in a footnote"])
def test_a_unit_written_beside_the_figures_is_read(tmp_path, name, write, line):
    write(tmp_path / name, line)
    read = UniversalIngester().ingest_file(str(tmp_path / name))
    assert (read.unit, read.currency, read.revenue) == ("Lakhs", "INR", [1380.0, 1560.0])


def test_plain_tally_accounts_are_taken_for_rupees_not_dollars():
    """"Secured Loans" holds the letters of the US regulator, the SEC."""
    read = _read("Particulars")
    assert (read["currency"], read["currency_named"]) == ("INR", False)
    assert _read("Particulars", "Common stock")["currency"] == "INR", "the Tally groups say more than one such word"


def test_lakhs_and_crores_are_rupees():
    accounts = pd.DataFrame([["Revenue", "1560"], ["Common stock", "100"]], columns=["Particulars (in lakhs)", "FY25"])
    assert StandardDetector().detect_currency_unit(accounts)["currency"] == "INR"


@pytest.mark.parametrize(("line", "currency"), [("Common stock", "USD"), ("SEC filing fees", "USD"), ("Secured loans", "INR")])
def test_only_american_words_are_taken_for_dollars(line, currency):
    accounts = pd.DataFrame([["Revenue", "1560"], [line, "100"]], columns=["Line item", "FY25"])
    assert StandardDetector().detect_currency_unit(accounts)["currency"] == currency


@pytest.mark.parametrize(("written", "unit"), [
    ("Crores", "Crores"), ("crore", "Crores"), ("INR Crores", "Crores"), ("Cr", "Crores"), ("lacs", "Lakhs"),
    ("USD Thousands", "Thousands"), ("K", "Thousands"), ("million", "Millions"), ("M", "Millions"), ("bn", "Billions"),
    ("full", FULL_AMOUNTS), ("Full amounts", FULL_AMOUNTS),
    ("dozens", None), ("", None), (None, None),
])
def test_a_unit_written_into_a_field_is_understood(written, unit):
    assert unit_in_field(written) == unit


def test_every_choice_is_a_unit():
    assert set(CHOICES) == {"full", "thousands", "lakhs", "millions", "crores", "billions"}
    assert set(CHOICES.values()) == set(MULTIPLIERS)
