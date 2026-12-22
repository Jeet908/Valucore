"""Quotes when Yahoo refuses its company-info lookup, and the paced universe refresh."""
from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from src.ingestion import market_universe as universe_module
from src.ingestion import yahoo_quote
from src.ingestion.live_web_scraper import LiveWebScraper
from src.ingestion.yahoo_quote import fetch_quote_info

REAL_SYNC_IN_BACKGROUND = universe_module.MarketUniverseManager.sync_in_background


class RefusedStock:
    """Yahoo as the live server sees it: company info refused, the rest served."""

    def __init__(self, meta=None, shares=2e9):
        self.meta = {"regularMarketPrice": 50.0, "currency": "USD", "regularMarketTime": time.time(),
                     "exchangeName": "NYQ", "longName": "Example Inc.", **(meta or {})}
        self.fast_info = {"shares": shares}

    @property
    def info(self):
        raise ConnectionError("User is unable to access this feature")

    def get_history_metadata(self):
        return self.meta


@pytest.fixture(autouse=True)
def statement_currency(monkeypatch):
    monkeypatch.setattr(yahoo_quote, "_statement_currency", lambda symbol: "USD")


def test_refused_info_falls_back_to_price_history_and_filings():
    info = fetch_quote_info(RefusedStock(), "EX")
    assert (info["currentPrice"], info["sharesOutstanding"], info["marketCap"]) == (50.0, 2e9, 100e9)
    assert (info["currency"], info["financialCurrency"], info["longName"]) == ("USD", "USD", "Example Inc.")
    assert "beta" not in info  # never invented
    assert info["statement_currency_missing"] is False


def test_pence_quote_gives_market_cap_in_pounds():
    info = fetch_quote_info(RefusedStock({"currency": "GBp", "regularMarketPrice": 1200.0}), "EX.L")
    assert info["marketCap"] == 24e9


@pytest.mark.parametrize("stock", [
    RefusedStock({"regularMarketPrice": None}),
    RefusedStock({"currency": None}),
    RefusedStock({"regularMarketTime": time.time() - 60 * 86400}),
    RefusedStock(shares=None),
    RefusedStock(shares=float("nan")),
])
def test_incomplete_or_stale_fallback_returns_no_quote(stock):
    assert fetch_quote_info(stock, "EX") == {}


def test_every_share_class_is_counted():
    info = {"currentPrice": 290.0, "sharesOutstanding": 5.9e9, "impliedSharesOutstanding": 12.3e9, "marketCap": 3.567e12}
    assert fetch_quote_info(SimpleNamespace(info=info), "GOOGL")["sharesOutstanding"] == 12.3e9


def _refused_with_statements():
    from tests.test_live_web_scraper import _fake_ticker

    stock = RefusedStock()
    fake = _fake_ticker()
    stock.income_stmt, stock.balance_sheet, stock.cashflow = fake.income_stmt, fake.balance_sheet, fake.cashflow
    return stock


REAL_EXTRACT = LiveWebScraper._extract_live_company


@pytest.fixture
def refused_yahoo(monkeypatch):
    import yfinance

    monkeypatch.setattr(yfinance, "Ticker", lambda symbol: _refused_with_statements())
    monkeypatch.setattr(LiveWebScraper, "_extract_live_company", staticmethod(REAL_EXTRACT))


def test_company_is_valued_with_its_assumed_beta_disclosed(refused_yahoo, tmp_path, monkeypatch):
    scraper = LiveWebScraper(output_inbox=str(tmp_path / "in"), output_inputs=str(tmp_path / "cfg"))
    note = "Beta of 1.00 is assumed, not reported"
    live, _, _ = scraper.discover_and_extract(ticker="EXMPL")
    assert (live["current_market_price"], live["shares_outstanding"], live["beta"]) == (50.0, 2.0, 1.0)
    assert live["data_source"].endswith(note)

    def offline(candidate):
        raise ConnectionError("offline")

    monkeypatch.setattr(LiveWebScraper, "_extract_live_company", staticmethod(offline))
    cached, _, _ = scraper.discover_and_extract(ticker="EXMPL")
    assert cached["data_source"].count(note) == 1


def test_unknown_statement_currency_is_refused(refused_yahoo, monkeypatch):
    monkeypatch.setattr(yahoo_quote, "_statement_currency", lambda symbol: None)
    with pytest.raises(ValueError, match="currency"):
        LiveWebScraper._extract_live_company({"ticker": "EX", "name": "Example", "industry": ""})


def _universe(tmp_path):
    return universe_module.MarketUniverseManager(cache_file=tmp_path / "universe.json")


def test_refresh_stops_asking_once_yahoo_stops_answering(monkeypatch, tmp_path):
    import yfinance

    asked = []

    def ticker(symbol):
        asked.append(symbol)
        if len(asked) > 3:
            raise ConnectionError("Too Many Requests")
        return SimpleNamespace(fast_info={"marketCap": 500e9, "currency": "USD"})

    monkeypatch.setattr(yfinance, "Ticker", ticker)
    result = _universe(tmp_path).sync_market_data()
    assert result["live_updated"] == 3
    assert len(asked) == 3 + universe_module.SYNC_MAX_MISSES


def test_background_refresh_runs_once_at_a_time(monkeypatch, tmp_path):
    import threading

    manager, release, pauses = _universe(tmp_path), threading.Event(), []

    def slow_sync(self, force=False, pause_seconds=0.0):
        pauses.append(pause_seconds)
        release.wait(10)

    monkeypatch.setattr(universe_module.MarketUniverseManager, "sync_market_data", slow_sync)
    assert REAL_SYNC_IN_BACKGROUND(manager) is True
    assert REAL_SYNC_IN_BACKGROUND(manager) is False
    release.set()
    assert manager._background_sync.acquire(timeout=10)
    assert pauses == [universe_module.SYNC_PAUSE_SECONDS]
