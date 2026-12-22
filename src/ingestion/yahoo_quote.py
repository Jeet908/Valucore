"""Price, share count and currency for a listed company from Yahoo Finance.

Yahoo refuses its company-info lookup from some cloud hosts while still serving price
history and filings. When that happens the same figures are read from those instead.
Nothing is estimated: a figure Yahoo does not return is left out.
"""
from __future__ import annotations

import logging
import math
import time
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

MAX_QUOTE_AGE_DAYS = 14  # an older last trade means delisted or suspended
TIMESERIES_URL = "https://query2.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/"
PENCE = {"GBp", "GBX"}


def _positive(value: Any) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def _epoch(value: Any) -> Optional[float]:
    return _positive(value.timestamp() if hasattr(value, "timestamp") else value)


def _statement_currency(symbol: str) -> Optional[str]:
    """The currency the company reports in, which can differ from the one it trades in."""
    from yfinance.data import YfData

    now = int(time.time())
    raw = YfData().get_raw_json(TIMESERIES_URL + symbol, params={
        "symbol": symbol, "type": "annualTotalRevenue,annualTotalAssets",
        "period1": now - 3 * 366 * 86400, "period2": now,
    })
    codes = {
        point["currencyCode"]
        for series in raw["timeseries"]["result"]
        for key, points in series.items() if key.startswith("annual")
        for point in points if point and point.get("currencyCode")
    }
    return codes.pop() if len(codes) == 1 else None


def _quote_without_info(stock: Any, symbol: str) -> Dict[str, Any]:
    meta = stock.get_history_metadata() or {}
    price = _positive(meta.get("regularMarketPrice"))
    traded_at = _epoch(meta.get("regularMarketTime"))
    currency = meta.get("currency")
    if not price or not currency or not traded_at or time.time() - traded_at > MAX_QUOTE_AGE_DAYS * 86400:
        return {}
    shares = _positive(stock.fast_info["shares"])
    if not shares:
        return {}
    quote = {
        "currentPrice": price,
        "currency": currency,
        "sharesOutstanding": shares,
        "marketCap": price * shares / (100.0 if currency in PENCE else 1.0),
        "exchange": meta.get("exchangeName"),
        "longName": meta.get("longName"),
        "shortName": meta.get("shortName"),
        "financialCurrency": _statement_currency(symbol),
    }
    return {key: value for key, value in quote.items() if value}


def fetch_quote_info(stock: Any, symbol: str) -> Dict[str, Any]:
    """Yahoo's company info, or the same fields from price history and filings if refused."""
    try:
        info = dict(stock.info or {})
    except Exception as exc:
        logger.warning("Company info refused for %s: %s", symbol, exc)
        info = {}
    price = info.get("currentPrice") or info.get("regularMarketPrice")
    if price and info.get("sharesOutstanding") and info.get("marketCap"):
        # `sharesOutstanding` counts one share class only; the implied count covers them all.
        return {**info, "sharesOutstanding": info.get("impliedSharesOutstanding") or info["sharesOutstanding"]}
    try:
        quote = _quote_without_info(stock, symbol)
    except Exception as exc:
        logger.warning("Price history fallback failed for %s: %s", symbol, exc)
        return info
    if not quote:
        return info
    return {**info, **quote, "statement_currency_missing": "financialCurrency" not in quote}
