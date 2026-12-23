"""A listed company is valued on real filings or not at all."""
from __future__ import annotations

import json
import uuid
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from financial_engine.benchmarks.market_inputs import market_inputs
from src.ingestion.live_web_scraper import (
    DOMAIN_CATALOG, FinancialCompany, LiveDataUnavailable, LiveWebScraper, SpendingNotReported, split_filing,
)
from src.portal import database
from src.portal.database import APIUsageEvent, Job, init_database, record_api_usage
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


@pytest.fixture
def no_bank_accounts(monkeypatch):
    from src.datalake.hydrator import EntityHydrator

    def missing(ticker, scale):
        raise ValueError("no accounts")

    monkeypatch.setattr(EntityHydrator, "_fetch_bank_accounts", staticmethod(missing))


def _scraper(tmp_path):
    return LiveWebScraper(output_inbox=str(tmp_path / "in"), output_inputs=str(tmp_path / "cfg"))


LISTED = [company for companies in DOMAIN_CATALOG.values() for company in companies]


@pytest.mark.parametrize("listed", LISTED, ids=lambda company: company["ticker"])
def test_the_catalog_says_who_a_company_is_and_nothing_about_its_value(listed):
    assert set(listed) == {"ticker", "name", "currency", "currency_unit", "shares_unit", "exchange", "industry"}


@pytest.mark.parametrize("ticker, currency", [("NVDA", "USD"), ("BEL.NS", "INR")])
def test_a_catalog_company_is_valued_on_the_inputs_every_company_gets(tmp_path, ticker, currency):
    company, _, config = _scraper(tmp_path).discover_and_extract(ticker=ticker)
    used, published = json.loads(Path(config).read_text(encoding="utf-8"))["valuation_inputs"], market_inputs(currency)
    names = ("risk_free_rate", "equity_risk_premium", "terminal_growth_rate")
    assert tuple(used[name] for name in names) == (
        published.risk_free_rate, published.equity_risk_premium, published.long_run_growth)
    assert used["beta"] == 1.0  # the fixture has no price history to measure one from


def test_inputs_attached_to_one_company_are_ignored(tmp_path):
    """A figure typed in for one company would change its value for no reason a reader could see."""
    own = {"risk_free_rate": 0.01, "equity_risk_premium": 0.01, "terminal_growth_rate": 0.09, "exit_multiple_ev_ebitda": 99.0,
           "debt_weight": 0.9}
    scraper = _scraper(tmp_path)
    assert scraper._build_engine_config({**_real(), **own}) == scraper._build_engine_config(_real())


@pytest.mark.parametrize("kwargs", [
    {"ticker": "CRM"},
    {"ticker": "TM"},
    {"ticker": "NOSUCH"},
    {"domain": "Any Random Domain"},
    {"domain": "Health Care"},
    {"domain": "All Global Sectors (Active Universe)"},
])
def test_offline_without_cache_is_refused(offline, no_bank_accounts, tmp_path, kwargs):
    with pytest.raises(LiveDataUnavailable):
        _scraper(tmp_path).discover_and_extract(**kwargs)
    assert len(offline) <= 3  # a random request must not hammer a rate-limited source


def test_offline_reuses_real_cached_filings_and_dates_them(offline, no_bank_accounts, tmp_path):
    scraper = _scraper(tmp_path)
    real = json.loads((tasks_inputs() / "live_cache" / "MCD.json").read_text(encoding="utf-8"))
    (scraper.live_cache_dir / "MCD.json").write_text(json.dumps(real), encoding="utf-8")

    for kwargs in ({"ticker": "MCD"}, {"domain": "All Global Sectors (Active Universe)"}):
        company, _, _ = scraper.discover_and_extract(**kwargs)
        assert company["ticker"] == "MCD"
        assert company["historicals"] == split_filing(real["historicals"])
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
        record_api_usage(db, tenant_id=user_id, endpoint="/api/v1/model/live-scrape", job_id=job_id)
        record_api_usage(db, tenant_id=user_id, endpoint=f"/api/v1/diagnostics/{job_id}", job_id=job_id)
    task = getattr(tasks.live_scrape_task, "run", None)
    args = (job_id, user_id, None, "random")
    task(*args, **task_kwargs) if task else tasks.live_scrape_task(None, *args, **task_kwargs)
    with database.SessionLocal() as db:
        job = db.get(Job, job_id)
        units = {e.endpoint.split("/")[3]: e.billable_units for e in db.query(APIUsageEvent).filter_by(job_id=job_id)}
        assert units["diagnostics"] == 1  # only the run itself is settled by its outcome
        return job.status, job.error_code, monthly_usage(db, user_id), units["model"]


def test_unavailable_data_fails_the_job_without_charging(offline, tmp_path):
    assert _run_job(tmp_path, ticker="CRM") == ("failed", "live_data_unavailable", 0, 0)


def test_non_positive_dcf_issues_no_report(monkeypatch, tmp_path):
    monkeypatch.setattr(tasks, "run_discovery_pipeline", lambda **_: {
        "engine_a_model": SimpleNamespace(value_per_share=-2.55), "company": {"ticker": "CRM"}, "paths": {},
    })
    assert _run_job(tmp_path, ticker="CRM") == ("failed", "no_positive_value", 0, 0)


LASTING_REASONS = [
    (SpendingNotReported, "spending_not_reported", "does not say"),
    (FinancialCompany, "financial_company", "bank, lender or insurer"),
]


@pytest.mark.parametrize("reason, code, wording", LASTING_REASONS)
def test_a_company_that_cannot_be_valued_is_told_why(monkeypatch, tmp_path, reason, code, wording):
    def refuse(candidate):
        raise reason("CB")

    monkeypatch.setattr(LiveWebScraper, "_extract_live_company", staticmethod(refuse))
    with pytest.raises(reason):
        _scraper(tmp_path).discover_and_extract(ticker="CB")

    monkeypatch.setattr(tasks, "run_discovery_pipeline", lambda **_: refuse(None))
    assert _run_job(tmp_path, ticker="CB") == ("failed", code, 0, 0)
    assert wording in tasks.JOB_ERROR_GUIDANCE[code] and "few minutes" not in tasks.JOB_ERROR_GUIDANCE[code]


def test_saved_filings_do_not_bring_a_financial_company_back(monkeypatch, tmp_path):
    def refuse(candidate):
        raise FinancialCompany("MCD")

    scraper = _scraper(tmp_path)
    scraper._save_cached_company("MCD", _real())
    monkeypatch.setattr(LiveWebScraper, "_extract_live_company", staticmethod(refuse))
    with pytest.raises(FinancialCompany):
        scraper.discover_and_extract(ticker="MCD", _skip_datalake=True)


LENDERS = ["AXP", "SCHW", "BAJFINANCE.NS"]


@pytest.mark.parametrize("ticker", LENDERS)
def test_lenders_are_valued_as_banks(offline, tmp_path, ticker):
    from financial_engine.valuation.bank_model import BANK_VALUATION_MODEL

    company, _, config = _scraper(tmp_path).discover_and_extract(ticker=ticker)
    assert company["model_archetype"] == "bank_fi" and offline == []
    assert company["exchange"] in {"NYSE", "NSE"}
    assert json.loads(Path(config).read_text(encoding="utf-8"))["metadata"]["valuation_model"] == BANK_VALUATION_MODEL


def _pick_from(monkeypatch, *tickers):
    from src.ingestion.market_universe import market_universe

    pool = [{"ticker": t, "name": t, "sector": "Financials", "currency": "INR" if t.endswith(".NS") else "USD"} for t in tickers]
    monkeypatch.setattr(market_universe, "get_top_100", lambda *_, **__: list(pool))


def test_a_random_pick_values_a_bank_as_a_bank(offline, monkeypatch, tmp_path):
    _pick_from(monkeypatch, "HDFCBANK.NS")
    company, _, _ = _scraper(tmp_path).discover_and_extract(domain="Financials", market="india")
    assert company["ticker"] == "HDFCBANK.NS" and company["model_archetype"] == "bank_fi" and offline == []


def test_a_random_pick_moves_on_from_a_bank_without_accounts(offline, no_bank_accounts, monkeypatch, tmp_path):
    scraper = _scraper(tmp_path)
    scraper._save_cached_company("MCD", _real())
    _pick_from(monkeypatch, "HDFCBANK.NS", "MCD")
    company, _, _ = scraper.discover_and_extract(domain="Financials", market="global")
    assert company["ticker"] == "MCD"


def _metered_job(status, **job_fields):
    init_database()
    job_id, user_id = str(uuid.uuid4()), f"meter_{uuid.uuid4().hex[:20]}"
    with database.SessionLocal() as db:
        db.add(database.User(id=user_id, email=f"{user_id}@example.test", org_id=user_id, email_verified=True))
        db.commit()
        db.add(Job(id=job_id, user_id=user_id, tenant_id=user_id, kind="file_upload", status=status,
                   workspace_path="unused", **job_fields))
        db.commit()
        record_api_usage(db, tenant_id=user_id, endpoint="/api/v1/model/generate-pack", job_id=job_id)
    return job_id


def _units(job_id):
    with database.SessionLocal() as db:
        return db.query(APIUsageEvent).filter_by(job_id=job_id).one().billable_units


@pytest.mark.parametrize("module_name", ["tasks", "jobs"])
def test_metered_unit_follows_the_outcome_through_retries(module_name):
    from src.portal import jobs

    update = tasks._update_job_status if module_name == "tasks" else jobs._update_job
    job_id = _metered_job("running")
    seen = []
    for status in ("failed", "failed", "running", "succeeded", "succeeded"):
        update(job_id, status=status)
        seen.append(_units(job_id))
    assert seen == [0, 0, 1, 1, 1]


def test_interrupted_jobs_are_not_billed(monkeypatch):
    stale = _metered_job("running", updated_at=database.utc_now() - timedelta(hours=3))
    active = _metered_job("running")
    monkeypatch.setattr(database, "_database_initialized", False)
    init_database()
    assert (_units(stale), _units(active)) == (0, 1)


def _real(ticker="MCD"):
    return json.loads((tasks_inputs() / "live_cache" / f"{ticker}.json").read_text(encoding="utf-8"))


def test_cached_filings_bring_no_assumptions_with_them(offline, tmp_path):
    scraper = _scraper(tmp_path)
    scraper._save_cached_company("NVDA", {**_real(), "ticker": "NVDA", "exit_multiple_ev_ebitda": 99.0, "debt_weight": 0.9})
    assert "exit_multiple_ev_ebitda" not in json.loads(scraper._cache_path_for("NVDA").read_text(encoding="utf-8"))
    # Files saved before this rule still hold another request's assumptions: ignore them.
    old = {**_real(), "ticker": "NVDA", "exit_multiple_ev_ebitda": 99.0, "debt_weight": 0.9}
    scraper._cache_path_for("NVDA").write_text(json.dumps(old), encoding="utf-8")

    company = scraper._live_or_cached(scraper._identity_candidate("NVDA", None))
    assert not {"exit_multiple_ev_ebitda", "debt_weight"} & set(company)
    assert company["beta"] == old["beta"]


def test_worked_out_sales_stay_disclosed_when_filings_are_reused(offline, tmp_path):
    scraper = _scraper(tmp_path)
    note = "Total sales were worked out"
    scraper._save_cached_company("MCD", {**_real(), "sales_source": note})
    company, _, _ = scraper.discover_and_extract(ticker="MCD", _skip_datalake=True)
    assert note in company["data_source"] and "fetched" in company["data_source"]


def test_an_assumed_beta_is_not_cached_as_reported(offline, tmp_path):
    scraper = _scraper(tmp_path)
    scraper._save_cached_company("MCD", {**_real(), "beta": 1.65, "beta_is_assumed": True})
    assert scraper._live_or_cached({"ticker": "MCD", "beta": 0.7})["beta"] == 0.7
    assert scraper._live_or_cached({"ticker": "MCD"})["beta"] == 1.0


def test_older_cache_files_keep_reported_betas_and_drop_assumed_ones(offline, tmp_path):
    scraper = _scraper(tmp_path)
    for saved, expected in ((0.399, 0.399), (1.65, 0.7), (0.85, 0.7), (1.0, 0.7)):  # 1.65 and 0.85 were typed in
        scraper._cache_path_for("MCD").write_text(json.dumps({**_real(), "beta": saved}), encoding="utf-8")
        assert scraper._live_or_cached({"ticker": "MCD", "beta": 0.7})["beta"] == expected
    scraper._save_cached_company("MCD", {**_real(), "beta": 1.65, "beta_is_assumed": False})
    assert scraper._live_or_cached({"ticker": "MCD", "beta": 0.7})["beta"] == 1.65


def test_cache_cleanup_failure_does_not_lose_fetched_filings(monkeypatch, tmp_path):
    def denied(*_, **__):
        raise PermissionError("read-only")

    monkeypatch.setattr("src.ingestion.live_web_scraper.os.replace", denied)
    monkeypatch.setattr("src.ingestion.live_web_scraper.Path.unlink", denied)
    _scraper(tmp_path)._save_cached_company("MCD", _real())  # logs, never raises


def test_a_failed_cache_write_keeps_the_previous_file(monkeypatch, tmp_path):
    scraper = _scraper(tmp_path)
    scraper._save_cached_company("MCD", _real())
    before = scraper._cache_path_for("MCD").read_bytes()

    def crash(payload, handle, **_):
        handle.write('{"half')
        raise OSError("disk full")

    monkeypatch.setattr("src.ingestion.live_web_scraper.json.dump", crash)
    scraper._save_cached_company("MCD", _real())
    assert scraper._cache_path_for("MCD").read_bytes() == before
    assert [p.name for p in scraper.live_cache_dir.iterdir()] == ["MCD.json"]


def _lake_corporate():
    from src.datalake.catalog_store import institutional_catalog

    listed = {c["ticker"] for d in DOMAIN_CATALOG.values() for c in d}
    items = institutional_catalog.query(universe_tag="fortune500", model_archetype="corporate", limit=200)["items"]
    return next(e for e in items if e["ticker"] not in listed)


def test_data_lake_lookup_uses_the_jobs_own_cache(offline, tmp_path):
    entity = _lake_corporate()
    scraper = _scraper(tmp_path)
    scraper._save_cached_company(entity["ticker"], {**_real(), "ticker": entity["ticker"]})
    company, _, _ = scraper.discover_and_extract(entity_id=entity["entity_id"])
    assert company["ticker"] == entity["ticker"]
    assert company["historicals"] == split_filing(_real()["historicals"])


def _hydrate_response():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from src.portal.datalake_routes import router

    app = FastAPI()
    app.include_router(router)
    return TestClient(app).post(f"/api/v1/datalake/hydrate/{_lake_corporate()['entity_id']}")


def test_hydrate_endpoint_reports_unavailable_data(offline):
    response = _hydrate_response()
    assert response.status_code == 503
    assert response.json()["status"] == "unavailable"
    assert response.json()["error_code"] == "live_data_unavailable"


@pytest.mark.parametrize("reason, code, wording", LASTING_REASONS)
def test_hydrate_endpoint_does_not_suggest_a_retry_that_cannot_help(monkeypatch, reason, code, wording):
    def refuse(candidate):
        raise reason("CB")

    monkeypatch.setattr(LiveWebScraper, "_extract_live_company", staticmethod(refuse))
    response = _hydrate_response()
    assert response.status_code == 422 and response.json()["error_code"] == code
    assert wording in response.json()["detail"] and "few minutes" not in response.json()["detail"]


def test_modelled_statements_stay_labelled_with_their_headline_source(tmp_path):
    from src.exporters.audit_annexure import source_label_for

    company, _, _ = _scraper(tmp_path).discover_and_extract(entity_id="ADV:DELOITTE")
    label = source_label_for(company)
    assert label.startswith("Modelled from headline figures, not reported statements. Headline source: ")


def _set_bank_quote(monkeypatch, quote):
    from src.datalake.hydrator import EntityHydrator

    def fetch(_ticker):
        if isinstance(quote, Exception):
            raise quote
        return quote

    monkeypatch.setattr(EntityHydrator, "_fetch_quote_info", staticmethod(fetch))


@pytest.mark.parametrize("quote", [
    ConnectionError("rate limited"),
    {},
    {"currentPrice": 300.0},
    {"sharesOutstanding": 2.7e9},
    {"currentPrice": float("nan"), "sharesOutstanding": 2.7e9},
    {"currentPrice": "n/a", "sharesOutstanding": 2.7e9},
])
def test_bank_without_a_real_quote_is_refused_and_not_charged(monkeypatch, tmp_path, quote):
    _set_bank_quote(monkeypatch, quote)
    assert _run_job(tmp_path, entity_id="US:JPM") == ("failed", "live_data_unavailable", 0, 0)


@pytest.mark.parametrize("entity_id,quote,expected", [
    ("US:JPM", {"currentPrice": 301.5, "sharesOutstanding": 2.7e9, "currency": "USD"}, (301.5, 2.7)),
    ("UK:HSBA.L", {"currentPrice": 1050.0, "sharesOutstanding": 17e9, "currency": "GBp"}, None),
])
def test_bank_price_and_shares_come_from_the_quote(monkeypatch, entity_id, quote, expected):
    from src.datalake.catalog_store import institutional_catalog
    from src.datalake.fx_service import get_fx_to_usd
    from src.datalake.hydrator import entity_hydrator

    entity = institutional_catalog.get(entity_id) or institutional_catalog.get(entity_id.split(":")[1])
    if expected is None:  # quoted in pence, reported in the bank's own currency
        expected = (round(10.5 * get_fx_to_usd("GBP") / get_fx_to_usd(entity.currency), 4), 17.0)
    _set_bank_quote(monkeypatch, quote)
    data = entity_hydrator.hydrate(entity).company_data
    assert (data["current_market_price"], data["shares_outstanding"]) == expected
