"""Accounts that do not say what unit their amounts are in: the site asks, and nothing is valued on a guess."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import fitz
import pytest
from openpyxl import load_workbook
from pptx import Presentation

from src import cli
from src.cli import process_file
from src.engine.history import UnitNotStated
from src.engine.orchestrator import ModelOrchestrator
from src.erp import ERP_ADAPTERS
from src.exporters.executive_pack import ExecutivePackCompiler
from src.ingestion.accounts import read_accounts
from src.ingestion.units import FULL_AMOUNTS, MULTIPLIERS
from src.portal import database, jobs
from src.portal.database import Job
from src.portal.plans import monthly_usage
from src.portal.progress_bus import get_job_progress_history
from src.portal.word_report import build_word_report
from src.workers.tasks import JOB_ERROR_GUIDANCE
from tests.test_audit_wording import sample_demo
from tests.test_saas_access import client  # noqa: F401  (a fixture)
from tests.test_word_report import _text
from tests.upload_run import run_upload

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "src/portal/static/templates"
OFFERED = re.findall(r'href="/static/templates/([\w.]+)"', (ROOT / "src/portal/index.html").read_text(encoding="utf-8"))
IN_LAKHS = (SAMPLES / "sample_tally_export.csv").read_text(encoding="utf-8")
IND_AS = json.loads((ROOT / "tests/fixtures/ind_as_fixture.json").read_text(encoding="utf-8"))
A_UNIT = re.compile(r"\b(?:crores?|lakhs?|millions?|billions?|thousands?)\b|\((?:M|Cr|B|K)\)", re.I)
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")


def _in_full_rupees() -> str:
    """The sample as Tally exports it: every rupee written out, and no word about the unit."""
    head, *rows = IN_LAKHS.splitlines()
    whole = [",".join([name, *(str(int(amount) * 100_000) for amount in amounts)])
             for name, *amounts in (row.split(",") for row in rows)]
    return "\n".join([head.replace(" (Rs in lakh)", ""), *whole]) + "\n"


SILENT = _in_full_rupees()


def _saved(folder: Path, accounts: str = SILENT, name: str = "tally.csv") -> Path:
    path = folder / name
    path.write_text(accounts, encoding="utf-8")
    return path


def _send(client, **fields: str):
    return client.post("/api/v1/model/generate-pack", headers={"X-Guest-Run": "1"}, data=fields,
                       files={"file": ("tally.csv", SILENT.encode("utf-8"), "text/csv")})


def _run(client, **fields: str) -> dict:
    """Uploads the accounts as a visitor would, and returns how the run ended."""
    sent = _send(client, **fields)
    assert sent.status_code == 202, sent.text
    return client.get(f"/api/v1/jobs/{sent.json()['job_id']}").json()


@pytest.fixture(scope="module")
def full_rupees(tmp_path_factory) -> dict:
    """The result for accounts in full rupees, with the unit and currency chosen by the person uploading."""
    folder = tmp_path_factory.mktemp("full_rupees")
    return run_upload(folder, _saved(folder), {"unit": FULL_AMOUNTS, "currency": "INR"})[0]


def test_the_run_asks_for_the_unit_and_values_the_file_once_it_is_told(client):
    asked = _run(client)
    question = {"currency": "INR", "currency_named": False, "latest_sales": 156_000_000.0}
    assert (asked["status"], asked["result"]) == ("failed", {"unit_question": question})
    assert asked["error"] == JOB_ERROR_GUIDANCE["unit_not_stated"]
    on_the_live_channel = get_job_progress_history(asked["job_id"])[-1]
    assert (on_the_live_channel["event_type"], on_the_live_channel["data"]["unit_question"]) == ("error", question)

    told = _run(client, unit="full", currency="INR")
    assert told["status"] == "succeeded", told
    assert (told["result"]["company"]["currency"], told["result"]["company"]["unit"]) == ("INR", FULL_AMOUNTS)
    history = client.get("/api/v1/jobs").json()["jobs"]
    assert [job["job_id"] for job in history] == [told["job_id"]], "a run that only asked is not a valuation"


def test_what_was_chosen_is_handed_over_with_the_file(client, monkeypatch):
    started: list[tuple] = []
    monkeypatch.setattr(jobs, "_run_upload_job_fallback", lambda *args: started.append(args))
    assert _send(client, unit=" lacs ", currency="inr").status_code == 202
    assert started[0][-1] == {"unit": "Lakhs", "currency": "INR"}


@pytest.mark.parametrize(("fields", "told"), [
    ({"unit": "dozens"}, "lakhs"), ({"unit": "full", "currency": "rupees"}, "INR"),
])
def test_a_unit_or_currency_that_does_not_exist_is_refused(client, fields, told):
    answer = _send(client, **fields)
    assert answer.status_code == 422 and told in answer.json()["detail"]
    with database.SessionLocal() as db:
        assert db.query(Job).count() == 0


@pytest.mark.parametrize(("name", "accounts", "currency_named"), [
    ("tally.csv", SILENT, False),
    ("accounts.json", json.dumps({**IND_AS, "metadata": {"currency": "INR", "unit": "dozens"}}), True),
])
def test_no_value_is_given_without_a_unit(tmp_path, name, accounts, currency_named):
    with pytest.raises(UnitNotStated, match="--unit") as refused:
        process_file(str(_saved(tmp_path, accounts, name)), output_dir=str(tmp_path / "out"))
    question = refused.value.details["unit_question"]
    assert question["currency_named"] is currency_named and question["latest_sales"] > 0
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("name", OFFERED)
def test_the_samples_the_site_offers_need_no_question(name):
    read = read_accounts(SAMPLES / name)
    assert read.currency_named and read.metadata["unit"] in MULTIPLIERS


@pytest.mark.parametrize("stated", [
    {"metadata": {"currency": "INR", "unit": "INR Crores"}}, {"currency": "INR", "unit": "Crores"},
], ids=["in the details", "beside the figures"])
def test_json_accounts_name_their_unit_in_a_field(tmp_path, stated):
    figures = {line: values for line, values in IND_AS.items() if line != "metadata"}
    read = read_accounts(_saved(tmp_path, json.dumps({**figures, **stated}), "accounts.json"))
    assert (read.metadata["currency"], read.currency_named, read.metadata["unit"]) == ("INR", True, "Crores")


def test_a_run_that_only_asked_is_not_charged(tmp_path):
    result, job_id, user_id = run_upload(tmp_path, _saved(tmp_path))
    assert result == {"status": "error", "error_code": "unit_not_stated"}
    with database.SessionLocal() as db:
        assert (db.get(Job, job_id).status, monthly_usage(db, user_id)) == ("failed", 0)


def test_the_command_line_says_how_to_state_the_unit_and_takes_it(tmp_path, monkeypatch):
    command = ["finmodel", "run", "--input", str(_saved(tmp_path)), "--output", str(tmp_path / "out")]
    monkeypatch.setattr(sys, "argv", command)
    with pytest.raises(SystemExit, match="--unit"):
        cli.main()

    ran = []
    monkeypatch.setattr(cli, "process_file", lambda path, **options: ran.append(options) or {"zip_path": "pack.zip"})
    monkeypatch.setattr(sys, "argv", [*command, "--unit", "lakhs", "--currency", "INR"])
    cli.main()
    assert ran[0]["metadata_override"] == {"unit": "lakhs", "currency": "INR"}


def test_the_reader_is_told_what_the_file_left_out_and_what_was_chosen(full_rupees):
    notes = full_rupees["model_notes"]
    assert "The file does not name its currency. Chosen when the model was run: INR." in notes
    assert f"The file does not clearly say what unit its amounts are in. Chosen when the model was run: {FULL_AMOUNTS}." in notes


def test_a_choice_that_differs_from_the_file_is_used_and_said(tmp_path):
    pack = process_file(str(_saved(tmp_path, IN_LAKHS)), output_dir=str(tmp_path / "out"), metadata_override={"unit": "crores"})
    accounts = pack["normalized"]
    assert (pack["metadata"]["unit"], accounts.unit, accounts.multiplier) == ("Crores", "Crores", 1e7)
    assert "The file gives its amounts in Lakhs. Chosen when the model was run: Crores." in accounts.history_notes


def test_a_choice_that_is_not_a_unit_is_not_passed_over(tmp_path):
    with pytest.raises(ValueError, match="dozens"):
        process_file(str(_saved(tmp_path, IN_LAKHS)), output_dir=str(tmp_path / "out"), metadata_override={"unit": "dozens"})


def _report_texts(result: dict) -> dict[str, str]:
    files = result["_private_files"]
    shapes = [shape for slide in Presentation(files["pptx_pitchbook"]).slides for shape in slide.shapes]
    cells = [cell.text for shape in shapes if shape.has_table for row in shape.table.rows for cell in row.cells]
    sheets = load_workbook(files["xlsx_model"])
    return {
        "PDF": "\n".join(page.get_text() for page in fitz.open(files["pdf_tearsheet"])),
        "PowerPoint": "\n".join([*(shape.text_frame.text for shape in shapes if shape.has_text_frame), *cells]),
        "Excel": "\n".join(str(cell.value) for sheet in sheets for row in sheet.iter_rows() for cell in row if cell.value),
        "memo": Path(files["investment_memo_md"]).read_text(encoding="utf-8"),
        "Word": _text(build_word_report(result)),
    }


def test_reports_on_full_amounts_print_no_unit(full_rupees):
    texts = _report_texts(full_rupees)
    assert {name: found.group(0) for name, text in texts.items() if (found := A_UNIT.search(text))} == {}
    assert "INR (Full amounts)" in texts["PDF"] and "INR (Full amounts)" in texts["PowerPoint"]
    assert "Amounts in INR\n" in texts["Excel"] and "*Amounts in INR, except per-share values.*" in texts["memo"]
    assert f"INR {full_rupees['company']['equity_value']:,.2f}\n" in texts["Word"]
    assert not [text for text in texts.values() if re.search(r"Shares Outstanding \(", text)]


def test_slides_do_not_guess_the_unit_of_the_shares(tmp_path):
    accounts = {**IND_AS, "metadata": {"name": "Kaveri", "currency": "INR"}}
    pack = ExecutivePackCompiler().compile_pack(ModelOrchestrator().run(accounts), accounts, accounts["metadata"], str(tmp_path))
    cells = [cell.text for slide in Presentation(pack["pptx_path"]).slides for shape in slide.shapes if shape.has_table
             for row in shape.table.rows for cell in row.cells]
    assert "Diluted Shares Outstanding" in cells


@needs_node
def test_the_page_shows_full_amounts_without_a_unit(full_rupees, tmp_path):
    saved = _saved(tmp_path, json.dumps(full_rupees), "result.json")
    run = subprocess.run([shutil.which("node"), str(ROOT / "tests/js/upload_results.mjs"), str(saved)],
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    shown = json.loads(run.stdout)
    assert {name: shown[name] for name in ("val-ev", "val-equity") if not re.fullmatch(r"\u20b9[\d,.]+ ?", shown[name])} == {}


@pytest.mark.parametrize("provider", sorted(ERP_ADAPTERS))
def test_an_accounting_sample_is_labelled_with_the_unit_of_its_figures(provider):
    adapter = ERP_ADAPTERS[provider]()
    ledger = adapter.fetch_trial_balance("sample_demo_token")
    sample = adapter.normalize_to_engine_payload(ledger, metadata={"name": "Demo"})
    sales_in_the_ledger = max(float(amount) for amount in re.findall(r"\d{6,}\.\d+", str(ledger)))
    unit = MULTIPLIERS[sample["metadata"]["unit"]]
    assert sample["historicals"]["revenue"][-1] * unit == pytest.approx(sales_in_the_ledger)


def test_the_accounting_sample_tells_the_page_and_the_reports_its_unit(tmp_path):
    result = sample_demo(tmp_path)
    assert result["company"]["unit"] == "Lakhs"
    pdf = "\n".join(page.get_text() for page in fitz.open(result["_private_files"]["pdf_tearsheet"]))
    assert "INR (Lakhs)" in pdf and "Shares Outstanding (Lakhs)" in pdf
