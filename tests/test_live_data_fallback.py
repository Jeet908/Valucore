"""A listed company is valued on real filings or not at all."""
from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

import pytest

from src.ingestion.live_web_scraper import DOMAIN_CATALOG, LiveDataUnavailable, LiveWebScraper
from src.portal import database
from src.portal.database import Job, init_database
from src.portal.plans import monthly_usage
from src.workers import tasks


@pytest.fixture
def offline(monkeypatch):
    calls = []

    def fail(candidate):
        calls.append(candidate["ticker"])
        raise ConnectionError("rate limited")

    monkeypatch.setattr(LiveWebScraper, "_extract_live_company", staticmethod(fail))
    return calls


def _scraper(tmp_path):
    return LiveWebScraper(output_inbox=str(tmp_path / "in"), output_inputs=str(tmp_path / "cfg"))


def test_catalog_holds_no_typed_in_financials():
    for companies in DOMAIN_CATALOG.values():
        for company in companies:
            assert not {"historicals", "years", "shares_outstanding", "current_market_price"} & set(company)


@pytest.mark.parametrize("kwargs", [
    {"ticker": "CRM"},
    {"ticker": "TM"},
    {"ticker": "NOSUCH"},
    {"domain": "Any Random Domain"},
    {"domain": "Health Care"},
    {"domain": "All Global Sectors (Active Universe)"},
])
def test_offline_without_cache_is_refused(offline, tmp_path, kwargs):
    with pytest.raises(LiveDataUnavailable):
        _scraper(tmp_path).discover_and_extract(**kwargs)
    assert len(offline) <= 3  # a random request must not hammer a rate-limited source


def test_offline_reuses_real_cached_filings_and_dates_them(offline, tmp_path):
    scraper = _scraper(tmp_path)
    real = json.loads((tasks_inputs() / "live_cache" / "MCD.json").read_text(encoding="utf-8"))
    (scraper.live_cache_dir / "MCD.json").write_text(json.dumps(real), encoding="utf-8")

    for kwargs in ({"ticker": "MCD"}, {"domain": "All Global Sectors (Active Universe)"}):
        company, _, _ = scraper.discover_and_extract(**kwargs)
        assert company["ticker"] == "MCD"
        assert company["historicals"] == real["historicals"]
        assert company["data_source"].startswith("Yahoo Finance annual statements and quote, fetched 20")


def test_jobs_share_one_filings_cache(offline, tmp_path):
    from discover_and_run import run_discovery_pipeline

    result = run_discovery_pipeline(ticker="MCD", mc_iterations=100, quiet=True, workspace_root=tmp_path)
    assert result["company"]["data_source"].startswith("Yahoo Finance annual statements and quote, fetched 20")


def tasks_inputs():
    import os
    from pathlib import Path

    return Path(os.environ["VALUCORE_INPUTS_DIR"])


def test_company_outside_the_catalog_uses_its_own_currency_defaults():
    candidate = LiveWebScraper._identity_candidate("RELIANCE.NS", {"name": "Reliance", "currency": "INR"})
    assert not {"risk_free_rate", "beta", "exit_multiple_ev_ebitda", "historicals"} & set(candidate)


def _run_job(tmp_path, **task_kwargs):
    init_database()
    user_id = f"guest_{uuid.uuid4().hex}"
    job_id = str(uuid.uuid4())
    with database.SessionLocal() as db:
        db.add(database.User(id=user_id, email=f"{user_id}@guest.valucore.local", org_id=user_id, email_verified=True))
        db.commit()
        db.add(Job(id=job_id, user_id=user_id, tenant_id=user_id, kind="live_scrape", status="pending",
                   workspace_path=str(tmp_path)))
        db.commit()
    task = getattr(tasks.live_scrape_task, "run", None)
    args = (job_id, user_id, None, "random")
    task(*args, **task_kwargs) if task else tasks.live_scrape_task(None, *args, **task_kwargs)
    with database.SessionLocal() as db:
        job = db.get(Job, job_id)
        return job.status, job.error_code, monthly_usage(db, user_id)


def test_unavailable_data_fails_the_job_without_charging(offline, tmp_path):
    assert _run_job(tmp_path, ticker="CRM") == ("failed", "live_data_unavailable", 0)


def test_non_positive_dcf_issues_no_report(monkeypatch, tmp_path):
    monkeypatch.setattr(tasks, "run_discovery_pipeline", lambda **_: {
        "engine_a_model": SimpleNamespace(value_per_share=-2.55), "company": {"ticker": "CRM"}, "paths": {},
    })
    assert _run_job(tmp_path, ticker="CRM") == ("failed", "no_positive_value", 0)
