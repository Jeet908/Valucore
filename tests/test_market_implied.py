"""Market-implied cross-check and working-capital day anchoring."""

import io
from types import SimpleNamespace

import pytest
from docx import Document

from financial_engine.valuation.market_implied import (
    implied_terminal_growth,
    implied_wacc,
    market_implied_check,
    price_per_share,
)
from src.ingestion.live_web_scraper import MAX_WORKING_CAPITAL_DAYS, latest_days
from src.portal.word_report import build_word_report

FCFF = [150.0, 157.0, 165.0, 173.0, 181.0]
DEBT, CASH, SHARES = 80.0, 36.0, 14.5


def _dcf(wacc=0.10, growth=0.04, exit_vps=320.0):
    return SimpleNamespace(
        fcff=FCFF, wacc=wacc, terminal_growth_rate=growth, base_debt=DEBT, base_cash=CASH,
        shares_outstanding=SHARES, value_per_share=price_per_share(FCFF, wacc, growth, DEBT, CASH, SHARES),
        value_per_share_exit_multiple=exit_vps,
    )


def test_implied_rates_reproduce_the_market_price():
    price = 340.0
    w = implied_wacc(price, FCFF, 0.04, DEBT, CASH, SHARES)
    g = implied_terminal_growth(price, FCFF, 0.10, DEBT, CASH, SHARES)
    assert price_per_share(FCFF, w, 0.04, DEBT, CASH, SHARES) == pytest.approx(price, rel=1e-6)
    assert price_per_share(FCFF, 0.10, g, DEBT, CASH, SHARES) == pytest.approx(price, rel=1e-6)
    assert w < 0.10 and g > 0.04  # a richer price needs a lower rate or higher growth


def test_check_explains_a_large_gap():
    dcf = _dcf()
    check = market_implied_check(dcf, dcf.value_per_share * 2, exit_multiple=30.0).to_dict()
    assert check["gap_pct"] == pytest.approx(-50.0)
    assert check["implied_wacc_pct"] < check["model_wacc_pct"]
    assert check["exit_multiple_value"] == 320.0
    assert "below the share price" in check["verdict"]


def test_check_reports_in_line_when_close():
    dcf = _dcf()
    check = market_implied_check(dcf, dcf.value_per_share * 1.05)
    assert check.verdict.startswith("In line with the market")


def test_no_check_without_price_or_cash_flows():
    assert market_implied_check(_dcf(), 0.0) is None
    assert market_implied_check(SimpleNamespace(**{**vars(_dcf()), "fcff": []}), 100.0) is None


def test_unreachable_price_returns_none_rate():
    assert implied_wacc(1e9, FCFF, 0.04, DEBT, CASH, SHARES) is None


def test_working_capital_days_follow_latest_balance_without_120_day_cap():
    # Apple-style aggregated payables: 212 on costs of 245 is ~316 days.
    assert latest_days([180.0, 212.344], [214.0, 245.232]) == pytest.approx(316.0, abs=0.1)
    assert latest_days([10.0], [0.0]) == 0.0
    assert latest_days([1e6], [1.0]) == MAX_WORKING_CAPITAL_DAYS


def test_word_report_includes_market_cross_check():
    check = market_implied_check(_dcf(), 340.0, exit_multiple=30.0).to_dict()
    result = {"company": {"name": "Apple Inc.", "ticker": "AAPL", "currency": "USD",
                          "fair_value_per_share": 170.0, "current_market_price": 340.0},
              "market_check": check}
    text = "\n".join(p.text for p in Document(io.BytesIO(build_word_report(result))).paragraphs)
    assert "Market cross-check" in text
    assert check["verdict"] in text
