"""The daily job builds the sample valuation and runs the tests. It only checks, and changes nothing in the repository.

It used to end by pushing refreshed files to main, which also redeploys the live site. It never got that far,
because it ran the tests through a script of our own that cannot supply pytest's fixtures.
"""
from __future__ import annotations

from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "weekly_valuation_pipeline.yml"


def _workflow() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def _steps() -> list[dict]:
    return [step for job in _workflow()["jobs"].values() for step in job["steps"]]


def _commands() -> list[str]:
    return [line.strip() for step in _steps() for line in step.get("run", "").splitlines() if line.strip()]


def test_the_job_may_only_read_the_repository():
    workflow = _workflow()

    assert workflow["permissions"] == {"contents": "read"}
    assert not any("permissions" in job for job in workflow["jobs"].values())


def test_the_job_never_commits_or_pushes():
    assert [line for line in _commands() if "git " in line] == []


def test_the_tests_run_with_pytest():
    commands = _commands()

    assert "python -m pytest -q" in commands
    assert not any("run_tests.py" in line for line in commands)


def test_the_job_still_starts_the_app_and_builds_the_sample_before_the_tests():
    commands = _commands()
    app, sample, tests = (
        next(i for i, line in enumerate(commands) if part in line) for part in ("/api/v1/health", "run_engine.py", "pytest")
    )

    assert app < sample < tests


def test_a_failing_step_fails_the_job():
    assert not any(step.get("continue-on-error") for step in _steps())
    assert not any("|| true" in line for line in _commands())


def test_the_job_runs_daily_and_can_be_started_by_hand():
    triggers = _workflow()[True]  # YAML reads the key "on" as true

    assert triggers["schedule"] == [{"cron": "0 0 * * *"}]
    assert "workflow_dispatch" in triggers
