"""The .zip report pack: which plans get it, and that no one is offered a file they would be refused."""
from __future__ import annotations

import json
import shutil
import subprocess
from datetime import timedelta
from pathlib import Path

import pytest

from src.portal import database
from src.portal.database import Job, Subscription, utc_now
from src.portal.plans import FEATURE_TIERS, has_plan_feature
from tests.test_saas_access import client, register_and_sign_in  # noqa: F401  (client is a fixture)

ROOT = Path(__file__).resolve().parents[1]
FILE_NAMES = {"zip_pack": "pack.zip", "xlsx_model": "model.xlsx", "pdf_tearsheet": "report.pdf"}


def _finished_job(client, tmp_path: Path, plan: str, days_left: int) -> str:
    """Signs in an account on this plan that has one finished valuation. Returns the valuation's id."""
    _, user_id = register_and_sign_in(client, "firm@example.com")
    job_id, folder = "finished-job", tmp_path / "reports"
    folder.mkdir()
    for name in FILE_NAMES.values():
        (folder / name).write_bytes(b"a report")
    result = {
        "files": {key: f"/api/v1/jobs/{job_id}/files/{key}" for key in FILE_NAMES},
        "_private_files": {key: str(folder / name) for key, name in FILE_NAMES.items()},
    }
    with database.SessionLocal() as db:
        db.add(Subscription(
            user_id=user_id, tenant_id=user_id, plan_key=plan, current_period_end=utc_now() + timedelta(days=days_left),
            status="trialing" if plan == "free_trial" else "active",
        ))
        db.add(Job(
            id=job_id, tenant_id=user_id, user_id=user_id, kind="file_upload", status="succeeded",
            workspace_path=str(folder), result_json=json.dumps(result), created_at=utc_now(), updated_at=utc_now(),
        ))
        db.commit()
    return job_id


def test_a_trial_includes_everything_in_pro():
    """The plan list promises "Everything in Pro while the trial lasts"."""
    for feature in FEATURE_TIERS:
        assert has_plan_feature("free_trial", feature) == has_plan_feature("pro", feature), feature


@pytest.mark.parametrize(("plan", "days_left", "gets_the_pack"), [
    ("free", 30, False),
    ("free_trial", 14, True),
    ("free_trial", -1, False),
    ("pro", 30, True),
    ("business", 30, True),
], ids=["free", "trial", "trial that has ended", "pro", "firm"])
def test_an_account_is_offered_exactly_the_files_it_can_download(client, tmp_path, plan, days_left, gets_the_pack):
    job_id = _finished_job(client, tmp_path, plan, days_left)
    after_the_run = client.get(f"/api/v1/jobs/{job_id}").json()["result"]["files"]
    in_the_history = client.get("/api/v1/jobs").json()["jobs"][0]["files"]

    can_download = {key for key in FILE_NAMES if client.get(f"/api/v1/jobs/{job_id}/files/{key}").status_code == 200}
    assert can_download == set(FILE_NAMES) - (set() if gets_the_pack else {"zip_pack"})
    assert set(after_the_run) == set(in_the_history) == can_download


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
@pytest.mark.parametrize("with_pack", [True, False], ids=["with the pack", "without it"])
def test_the_download_window_shows_only_the_files_there_are(with_pack):
    files = {key: f"/files/{key}" for key in FILE_NAMES if with_pack or key != "zip_pack"}
    run = subprocess.run([shutil.which("node"), str(ROOT / "tests" / "js" / "report_pack.mjs"), json.dumps(files)],
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout) == {
        "pack card": with_pack, "Excel card": True, "button on the pack's tab": with_pack, "button on another tab": True,
    }
