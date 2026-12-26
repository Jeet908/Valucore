"""The suite itself: no test, shared fixture or background job may ask Yahoo Finance for anything."""
from __future__ import annotations

import threading
from types import SimpleNamespace
from typing import Any, Callable, Dict, List

import pytest

from src.datalake.hydrator import EntityHydrator
from src.ingestion import market_beta
from src.ingestion.live_web_scraper import LiveWebScraper
from src.ingestion.market_universe import MarketUniverseManager


def _lookups() -> Dict[str, Callable[..., Any]]:
    """What fetches a company's figures at this moment."""
    return {"accounts": LiveWebScraper._extract_live_company, "beta": market_beta.measure_beta,
            "quote": EntityHydrator._fetch_quote_info, "bank accounts": EntityHydrator._fetch_bank_accounts}


# Taken while pytest collects the tests, when no fixture is in place yet.
REAL_LOOKUPS, REFRESH_BEFORE_THE_TESTS = _lookups(), MarketUniverseManager.sync_in_background


@pytest.fixture(scope="module")
def shared() -> Dict[str, Callable[..., Any]]:
    """What a fixture that several tests share would fetch figures with."""
    return _lookups()


def test_a_shared_fixture_is_as_offline_as_a_test(shared: Dict[str, Callable[..., Any]]) -> None:
    assert shared == _lookups()
    assert [name for name, lookup in shared.items() if lookup is REAL_LOOKUPS[name]] == []


def test_the_daily_refresh_cannot_start_outside_a_test() -> None:
    # app.py starts it 15 seconds after it is imported, whatever pytest is doing at that moment.
    asked: List[str] = []
    manager = SimpleNamespace(_background_sync=threading.Lock(), sync_market_data=lambda **_: asked.append("Yahoo"))
    assert REFRESH_BEFORE_THE_TESTS(manager) is False
    assert asked == []
