"""Equity beta measured from a share's own price history.

Weekly returns over five years are regressed on the index of the exchange the share trades
on. Yahoo's published beta is measured against a US index for every company, which puts
large Indian and UK companies close to zero, so it is used for US listings only.
"""
from __future__ import annotations

import logging
import math
import threading
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger(__name__)

US_INDEX = ("^GSPC", "S&P 500")
# Yahoo ticker suffix -> index of that exchange. No suffix means a US listing.
INDEX_BY_SUFFIX: Dict[str, Tuple[str, str]] = {
    "": US_INDEX,
    "NS": ("^NSEI", "Nifty 50"),
    "BO": ("^BSESN", "BSE Sensex"),
    "L": ("^FTSE", "FTSE 100"),
    "PA": ("^FCHI", "CAC 40"),
    "DE": ("^GDAXI", "DAX"),
    "AS": ("^AEX", "AEX"),
    "SW": ("^SSMI", "SMI"),
    "T": ("^N225", "Nikkei 225"),
    "HK": ("^HSI", "Hang Seng"),
    "AX": ("^AXJO", "S&P/ASX 200"),
    "TO": ("^GSPTSE", "S&P/TSX Composite"),
}
MIN_WEEKS = 104
MAX_STANDARD_ERROR = 0.35  # wider than this and the estimate says little
INDEX_CACHE_SECONDS = 12 * 3600

_index_cache: Dict[str, Tuple[float, Any]] = {}
_index_lock = threading.Lock()


@dataclass(frozen=True)
class Beta:
    value: float
    source: str


def _index_for(symbol: str) -> Optional[Tuple[str, str]]:
    return INDEX_BY_SUFFIX.get(symbol.upper().rpartition(".")[2] if "." in symbol else "")


def _weekly_closes(stock: Any) -> Any:
    closes = stock.history(period="5y", interval="1wk", auto_adjust=True)["Close"].dropna()
    closes = closes[closes > 0]
    closes.index = closes.index.tz_localize(None).to_period("W")
    return closes[~closes.index.duplicated(keep="last")].iloc[:-1]  # the last week is unfinished


def _index_closes(index_symbol: str) -> Any:
    """Every company on an exchange shares one index, so it is fetched once and kept."""
    import yfinance as yf

    with _index_lock:
        fetched_at, closes = _index_cache.get(index_symbol, (0.0, None))
        if closes is None or time.time() - fetched_at > INDEX_CACHE_SECONDS:
            closes = _weekly_closes(yf.Ticker(index_symbol))
            if len(closes) > MIN_WEEKS:
                _index_cache[index_symbol] = (time.time(), closes)
        return closes


def _regress(share: Any, index: Any) -> Tuple[float, float, int]:
    """Slope of share returns on index returns, its standard error, and the weeks used."""
    import numpy as np

    weeks = share.index.intersection(index.index)
    x = np.diff(np.log(index[weeks].to_numpy(dtype=float)))
    y = np.diff(np.log(share[weeks].to_numpy(dtype=float)))
    count = len(x)
    if count < MIN_WEEKS:
        raise ValueError(f"only {count} weeks of shared price history")
    x_dev, y_dev = x - x.mean(), y - y.mean()
    spread = float(x_dev @ x_dev)
    slope = float(x_dev @ y_dev) / spread
    residual = y_dev - slope * x_dev
    return slope, math.sqrt(float(residual @ residual) / (count - 2) / spread), count


def measure_beta(symbol: str, stock: Any = None) -> Optional[Beta]:
    """Beta from price history, or None when it cannot be measured reliably."""
    index = _index_for(symbol)
    if index is None:
        logger.info("No benchmark index is mapped for %s", symbol)
        return None
    try:
        if stock is None:
            import yfinance as yf

            stock = yf.Ticker(symbol)
        slope, error, weeks = _regress(_weekly_closes(stock), _index_closes(index[0]))
        if not (math.isfinite(slope) and slope > 0 and error <= MAX_STANDARD_ERROR):
            raise ValueError(f"estimate {slope:.2f} with standard error {error:.2f} is not reliable")
    except Exception as exc:
        logger.warning("Beta could not be measured for %s: %s", symbol, exc)
        return None
    value = round(slope, 2)
    return Beta(value, f"Beta of {value:.2f} measured against the {index[1]} over {weeks} weekly returns")


def reported_beta(symbol: str, value: Any) -> Optional[Beta]:
    """Yahoo's published beta, for US listings only: elsewhere it uses the wrong index."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or _index_for(symbol) != US_INDEX:
        return None
    return Beta(number, f"Beta of {number:.2f} as published by Yahoo Finance")


def assumed_beta(value: float) -> Beta:
    return Beta(float(value), f"Beta of {float(value):.2f} is assumed, not reported")
