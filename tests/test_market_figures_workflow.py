"""The monthly check proposes newly published figures on a branch and in an issue, and changes nothing by itself."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Dict, List

import pytest

yaml = pytest.importorskip("yaml")

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / ".github" / "workflows" / "refresh-market-inputs.yml"
RATES = "financial_engine/benchmarks/market_inputs.json"
INDUSTRIES = "financial_engine/benchmarks/damodaran.json"
BASH = shutil.which("bash")
# Windows has a "bash" of its own that opens Linux, where these folders have other names.
needs_bash = pytest.mark.skipif(not BASH or "system32" in BASH.lower(), reason="Git's bash is not installed")
FAKE_GH = """#!/usr/bin/env bash
echo "$*" >> "$GH_LOG"
if [ "$1 $2" = "issue list" ]; then echo 31; fi
if [ "$1 $2" = "issue create" ]; then cp "$6" "$GH_LOG.body"; fi
"""


def _steps() -> List[dict]:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["propose"]["steps"]


def _step(name: str) -> dict:
    return next(step for step in _steps() if step["name"] == name)


@pytest.fixture
def workspace(tmp_path: Path) -> Dict[str, Path]:
    """A small copy of the repository with somewhere to push to, and a stand-in for GitHub's own command."""
    places = {name: tmp_path / name for name in ("remote", "repo", "bin", "runner")}
    for place in places.values():
        place.mkdir()
    _git(places["remote"], "init", "--bare", "-b", "main")
    _git(places["repo"], "init", "-b", "main")
    for path in (RATES, INDUSTRIES):
        (places["repo"] / path).parent.mkdir(parents=True, exist_ok=True)
        (places["repo"] / path).write_text("{}\n", encoding="utf-8", newline="\n")
    _git(places["repo"], "add", ".")
    _git(places["repo"], "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-m", "start")
    _git(places["repo"], "remote", "add", "origin", str(places["remote"]))
    _git(places["repo"], "push", "origin", "main")
    fake = places["bin"] / "gh"
    fake.write_text(FAKE_GH, encoding="utf-8", newline="\n")
    fake.chmod(0o755)
    return {**places, "log": tmp_path / "gh.log"}


def _git(folder: Path, *arguments: str) -> str:
    done = subprocess.run(["git", *arguments], cwd=folder, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def _propose(place: Dict[str, Path]) -> str:
    script = place["runner"] / "step.sh"
    script.write_text(_step("Propose what changed")["run"], encoding="utf-8", newline="\n")
    done = subprocess.run([BASH, "-e", str(script)], cwd=place["repo"], capture_output=True, text=True, encoding="utf-8", timeout=60, env={
        **os.environ, "PATH": f"{place['bin']}{os.pathsep}{os.environ['PATH']}", "GH_LOG": place["log"].as_posix(),
        "RUNNER_TEMP": place["runner"].as_posix(), "GITHUB_SERVER_URL": "https://github.com", "GITHUB_REPOSITORY": "owner/repo",
        "GITHUB_REF_NAME": "main", "GITHUB_RUN_ID": "77", "GITHUB_RUN_ATTEMPT": "1",
    })
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


@needs_bash
def test_new_figures_go_to_a_branch_of_their_own_and_into_an_issue(workspace):
    (workspace["repo"] / RATES).write_text('{"new": 1}\n', encoding="utf-8", newline="\n")
    (workspace["runner"] / "summary.md").write_text("| USD | 4.75% → 4.80% |\n", encoding="utf-8")
    before = _git(workspace["remote"], "rev-parse", "main")
    _propose(workspace)

    assert _git(workspace["remote"], "rev-parse", "main") == before  # nothing is used until it is approved
    branch = next(b.strip() for b in _git(workspace["remote"], "branch", "--list", "market-figures/*").splitlines())
    assert _git(workspace["remote"], "diff", "--name-only", "main", branch) == RATES
    calls = workspace["log"].read_text(encoding="utf-8")
    assert calls.index("issue close 31") < calls.index("issue create")  # an older proposal is replaced
    body = Path(f"{workspace['log']}.body").read_text(encoding="utf-8")
    assert "4.75% → 4.80%" in body
    assert f"https://github.com/owner/repo/compare/main...{branch}?expand=1" in body
    assert "industry averages" not in body


@needs_bash
def test_a_new_edition_of_the_industry_averages_is_proposed_and_named(workspace):
    (workspace["repo"] / INDUSTRIES).write_text('{"new": 1}\n', encoding="utf-8", newline="\n")
    _propose(workspace)
    assert "industry averages" in Path(f"{workspace['log']}.body").read_text(encoding="utf-8")


@needs_bash
def test_nothing_is_proposed_when_nothing_newer_is_published(workspace):
    assert "Nothing newer" in _propose(workspace)
    assert not workspace["log"].exists()
    assert _git(workspace["remote"], "branch", "--list", "market-figures/*") == ""


def test_the_check_runs_every_month_and_a_source_it_cannot_read_makes_it_fail():
    text = WORKFLOW.read_text(encoding="utf-8")
    minute, hour, day, month, weekday = yaml.safe_load(text)[True]["schedule"][0]["cron"].split()  # YAML reads "on" as True
    assert day.isdigit() and (month, weekday) == ("*", "*")
    commands = " ".join(step.get("run", "") for step in _steps())
    for script in ("scripts/refresh_market_inputs.py", "scripts/build_damodaran_benchmarks.py"):
        assert script in commands and (ROOT / script).is_file()
    readers = [step["id"] for step in _steps() if step.get("continue-on-error")]
    last = _steps()[-1]
    assert len(readers) == 2 and all(f"steps.{reader}.outcome == 'failure'" in last["if"] for reader in readers)
    assert "exit 1" in last["run"]
