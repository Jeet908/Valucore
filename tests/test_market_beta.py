"""Beta measured from price history, its fallbacks, and how the source is disclosed."""
from __future__ import annotations

import json
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from src.datalake.hydrator import EntityHydrator
from src.datalake.catalog_store import institutional_catalog
from src.ingestion import market_beta
from src.ingestion.live_web_scraper import LiveWebScraper

REAL_MEASURE = market_beta.measure_beta
REAL_EXTRACT = LiveWebScraper._extract_live_company


def _stock(returns, extra=None):
    dates = pd.date_range("2021-12-20", periods=len(returns) + 1, freq="W-MON", tz="America/New_York")
    closes = 100 * np.exp(np.concatenate([[0.0], np.cumsum(returns)]))
    return SimpleNamespace(history=lambda **_: pd.DataFrame({"Close": closes}, index=dates), **(extra or {}))


def _market(weeks=260, seed=7):
    return np.random.default_rng(seed).normal(0.002, 0.02, weeks)


@pytest.fixture
def yahoo(monkeypatch):
    """Index history from a fixed random walk; returns the index symbols asked for."""
    import yfinance

    asked = []

    def ticker(symbol):
        asked.append(symbol)
        return _stock(_market())

    monkeypatch.setattr(market_beta, "_index_cache", {})
    monkeypatch.setattr(market_beta, "measure_beta", REAL_MEASURE)
    monkeypatch.setattr(yfinance, "Ticker", ticker)
    return asked


def _noise(scale, seed=11, weeks=260):
    return np.random.default_rng(seed).normal(0.0, scale, weeks)


def test_beta_is_the_slope_on_the_home_index(yahoo):
    beta = REAL_MEASURE("TCS.NS", _stock(1.3 * _market()))
    assert beta.value == 1.3
    assert beta.source == "Beta of 1.30 measured against the Nifty 50 over 259 weekly returns"
    assert yahoo == ["^NSEI"]


def test_index_history_is_fetched_once(yahoo):
    REAL_MEASURE("AAPL", _stock(1.1 * _market()))
    REAL_MEASURE("BRK-B", _stock(0.6 * _market()))
    assert yahoo == ["^GSPC"]


@pytest.mark.parametrize("symbol, returns", [
    ("AAPL", _market()[:80]),                      # too short a history
    ("AAPL", _market() + _noise(0.5)),             # too noisy to mean anything
    ("AAPL", -0.4 * _market()),                    # below zero
    ("X.UNKNOWN", 1.1 * _market()),                # no index for the exchange
])
def test_unreliable_estimates_are_rejected(yahoo, symbol, returns):
    assert REAL_MEASURE(symbol, _stock(returns)) is None


def test_refused_price_history_is_not_an_error(yahoo):
    def refuse(**_):
        raise ConnectionError("Too Many Requests")

    assert REAL_MEASURE("AAPL", SimpleNamespace(history=refuse)) is None


def test_published_beta_is_used_for_us_listings_only():
    assert market_beta.reported_beta("AAPL", 1.071).source == "Beta of 1.07 as published by Yahoo Finance"
    assert market_beta.reported_beta("TCS.NS", 0.066) is None
    assert market_beta.reported_beta("AAPL", None) is None
    assert market_beta.reported_beta("AAPL", float("nan")) is None


def test_measured_beta_reaches_the_valuation_and_survives_the_cache(yahoo, tmp_path, monkeypatch):
    import yfinance

    from tests.test_live_web_scraper import _fake_ticker

    company = _fake_ticker()
    company.history = _stock(1.3 * _market()).history
    monkeypatch.setattr(yfinance, "Ticker", lambda s: _stock(_market()) if s.startswith("^") else company)
    monkeypatch.setattr(LiveWebScraper, "_extract_live_company", staticmethod(REAL_EXTRACT))
    scraper = LiveWebScraper(output_inbox=str(tmp_path / "in"), output_inputs=str(tmp_path / "cfg"))
    note = "Beta of 1.30 measured against the S&P 500"

    live, _, _ = scraper.discover_and_extract(ticker="EXMPL")
    assert live["beta"] == 1.3 and note in live["data_source"]

    def offline(candidate):
        raise ConnectionError("offline")

    monkeypatch.setattr(LiveWebScraper, "_extract_live_company", staticmethod(offline))
    cached, _, _ = scraper.discover_and_extract(ticker="EXMPL")
    assert cached["beta"] == 1.3 and cached["data_source"].count(note) == 1


def test_older_saved_betas_for_non_us_listings_are_dropped(tmp_path):
    scraper = LiveWebScraper(output_inbox=str(tmp_path / "in"), output_inputs=str(tmp_path / "cfg"))
    saved = {"ticker": "TCS.NS", "beta": 0.066, "_beta_reported": True, "_cached_epoch": 1.0, "historicals": {}}
    scraper._cache_path_for("TCS.NS").write_text(json.dumps(saved), encoding="utf-8")
    assert "beta" not in scraper._load_cached_company("TCS.NS", max_age_hours=0)


@pytest.mark.parametrize("measured, value, note", [
    (market_beta.Beta(1.03, "Beta of 1.03 measured"), 1.03, "Beta of 1.03 measured"),
    (None, 1.05, "Beta of 1.05 is assumed, not reported"),
])
def test_bank_beta_is_measured_or_labelled_as_assumed(monkeypatch, measured, value, note):
    monkeypatch.setattr(market_beta, "measure_beta", lambda symbol, stock=None: measured)
    data, _, source = EntityHydrator()._hydrate_bank(institutional_catalog.get("US:JPM"))
    assert data["beta"] == value and source.endswith(note)
