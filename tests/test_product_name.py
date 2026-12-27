"""The product is called Parvouch everywhere a customer looks; it was called ValuCore before."""
from __future__ import annotations

import base64
import hashlib
import io
import re
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from docx import Document
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from pptx import Presentation

from app import app
from src.portal import database, dependencies, security
from src.portal.word_report import build_word_report
from tests.test_tally_groups import tally_xlsx  # noqa: F401  (fixture)
from tests.test_verifiable_reports import _pdf_text, _result

ROOT = Path(__file__).resolve().parent.parent
PAGES = ("/", "/app", "/pricing", "/verify", "/tools/rule-11ua-calculator", "/tools/dcf-calculator", "/terms", "/privacy", "/about", "/contact", "/refunds")
OLD_ICON = "M8 10 L20 31 L32 10"

# The old name stays only where changing it would break something, or where it explains the change.
STILL_ALLOWED = re.compile(
    r"valucore\.onrender\.com"          # the site's address, until it moves
    r"|VALUCORE_[A-Z_]+"                 # folder settings
    r"|guest\.valucore\.local"          # saved visitors' placeholder addresses
    r"|valucore-dev-only-token-key"      # makes the local key that opens saved tokens
    r"|valucore_pending_firm_invite"     # invitations waiting in browsers
    r"|formerly ValuCore|former name, ValuCore|ValuCore, its former name"
)


def _sources() -> list[Path]:
    kinds = {".py", ".html", ".js", ".css", ".json"}
    found = [ROOT / "app.py"]
    for folder in ("src", "financial_engine", "scripts", "benchmarks"):
        found += [path for path in (ROOT / folder).rglob("*") if path.suffix in kinds and "scratch" not in path.parts]
    return found


def _guides() -> list[Path]:
    dated_record = "LAUNCH_HARDENING_REVIEW.md"  # says what was found on a given day
    return [path for folder in (ROOT, ROOT / "docs") for path in folder.glob("*.md") if path.name not in (dated_record, "CLAUDE.md")]


def _old_names(paths: list[Path]) -> list[str]:
    return [
        f"{path.relative_to(ROOT).as_posix()}:{number}"
        for path in paths
        for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1)
        if "valucore" in STILL_ALLOWED.sub("", line).lower()
    ]


def test_the_old_name_is_left_only_where_it_must_be() -> None:
    assert _old_names(_sources()) == []


def test_the_readme_and_guides_carry_the_new_name() -> None:
    assert _old_names(_guides()) == []
    assert (ROOT / "README.md").read_text(encoding="utf-8").startswith("# Parvouch")


@pytest.mark.parametrize("path", PAGES)
def test_every_page_carries_the_new_name_and_icon(path: str) -> None:
    page = TestClient(app).get(path).text
    title = re.search(r"<title>(.*?)</title>", page, re.S)
    assert title and "Parvouch" in title.group(1)
    assert OLD_ICON not in page


@pytest.mark.parametrize("path", ["/", "/verify"])
def test_people_who_knew_the_old_name_are_told(path: str) -> None:
    assert re.search(r"formerly ValuCore|former name, ValuCore", TestClient(app).get(path).text)


def test_every_report_carries_the_new_name(tally_xlsx: Path, tmp_path: Path) -> None:  # noqa: F811
    from src.cli import process_file

    pack = process_file(str(tally_xlsx), output_dir=str(tmp_path))
    slides = "\n".join(shape.text_frame.text for slide in Presentation(pack["pptx_path"]).slides
                       for shape in slide.shapes if shape.has_text_frame)
    pdf = _pdf_text(pack["pdf_path"]).decode("latin-1")
    word = "\n".join(p.text for p in Document(io.BytesIO(build_word_report(_result()))).paragraphs)
    for text in (slides, pdf, word):
        assert "parvouch" in text.lower()
        assert "valucore" not in STILL_ALLOWED.sub("", text).lower()
    workbook = load_workbook(pack["xlsx_path"])
    cells = (cell for sheet in workbook for row in sheet.iter_rows() for cell in row)
    written = [str(cell.value) for cell in cells if cell.value is not None]
    assert not [text for text in written if "valucore" in STILL_ALLOWED.sub("", text).lower()]


def test_names_that_saved_data_depends_on_did_not_change(monkeypatch: pytest.MonkeyPatch) -> None:
    """Renaming these would sign people out, lose their free-run mark or make saved tokens unreadable."""
    assert (security.SESSION_COOKIE, security.CSRF_COOKIE) == ("marketlens_session", "marketlens_csrf")
    assert "@guest.valucore.local" in Path(dependencies.__file__).read_text(encoding="utf-8")
    for name in ("TOKEN_ENCRYPTION_KEY", "SESSION_SECRET", "APP_ENV", "RENDER"):
        monkeypatch.delenv(name, raising=False)
    key = base64.urlsafe_b64encode(hashlib.sha256(b"valucore-dev-only-token-key").digest())
    saved_before_the_rename = Fernet(key).encrypt(b"saved-token").decode()
    assert database.decrypt_token(saved_before_the_rename) == "saved-token"
