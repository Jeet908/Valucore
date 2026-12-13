"""Test isolation: every run writes into a throwaway directory, never into the repo.

Without this, the suite overwrote committed files in benchmarks/, client_inbox/ and
inputs/, and shared a portal database across runs (so a fixed test email could already
belong to an earlier run's organisation). The environment is set at import time so it
is in place before any application module reads it.
"""
from __future__ import annotations

import atexit
import os
import shutil
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
_RUN_DIR = Path(tempfile.mkdtemp(prefix="valucore-tests-"))

_inputs_dir = _RUN_DIR / "inputs"
# Seed with the committed inputs (universe cache, live_cache snapshots) so tests stay
# offline and deterministic while any writes land in the copy.
shutil.copytree(PROJECT_ROOT / "inputs", _inputs_dir)

os.environ["MARKETLENS_DATA_DIR"] = str(_RUN_DIR / "data")
os.environ["VALUCORE_INBOX_DIR"] = str(_RUN_DIR / "client_inbox")
os.environ["VALUCORE_INPUTS_DIR"] = str(_inputs_dir)
os.environ["VALUCORE_BENCHMARK_DIR"] = str(_RUN_DIR / "benchmarks")
os.environ.pop("DATABASE_URL", None)
# No test may send real email: drop any delivery settings exported on the developer's
# machine. Tests that exercise delivery set these themselves and fake the transport.
for _email_var in ("BREVO_API_KEY", "EMAIL_FROM", "SMTP_HOST", "SMTP_FROM", "SMTP_USERNAME",
                   "SMTP_PASSWORD", "SMTP_PORT", "SMTP_USE_SSL"):
    os.environ.pop(_email_var, None)

(_RUN_DIR / "benchmarks").mkdir()

atexit.register(shutil.rmtree, _RUN_DIR, ignore_errors=True)
