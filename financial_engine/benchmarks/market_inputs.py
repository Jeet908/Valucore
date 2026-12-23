"""Risk-free rate, equity risk premium and long-run growth for each currency, from published figures.

market_inputs.json holds the published figures with each source's address and date;
scripts/refresh_market_inputs.py builds it. This module does the arithmetic and says in words
where each rate came from. A currency the file does not cover is refused: never a default.

The method is Aswath Damodaran's. The risk-free rate is the 10-year government yield less what
investors ask for the risk that the government does not pay. The equity risk premium is that of a
mature market plus the country's own. No company can outgrow the economy forever, so long-run
growth is that of the economy, and never more than the risk-free rate.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

DATA_FILE = Path(__file__).with_name("market_inputs.json")
MAX_AGE_DAYS = 365
OLD_FIGURES = "Some of these market figures are more than a year old. Check them before relying on this value."


class NoPublishedRates(LookupError):
    """There are no published figures on file for this currency."""


@dataclass(frozen=True)
class MarketInputs:
    risk_free_rate: float
    equity_risk_premium: float
    long_run_growth: float
    notes: Tuple[str, ...]  # one sentence per rate: how it was worked out, from which source and when


@lru_cache(maxsize=1)
def published_figures() -> Dict[str, Any]:
    return json.loads(DATA_FILE.read_text(encoding="utf-8"))


def _rounded(rate: float) -> float:
    """To 0.01%, before adding up, so the parts a reader sees always add up to the rate used."""
    return round(float(rate), 4)


def _day(text: str) -> date:
    return date.fromisoformat(text if len(text) == 10 else f"{text}-01")


def _when(text: str) -> str:
    """'2026-11' as 'November 2026', and '2026-12-01' as '1 December 2026'."""
    day = _day(text)
    return f"{day.day} {day:%B %Y}" if len(text) == 10 else f"{day:%B %Y}"


def _risk_free(row: Dict[str, Any], data: Dict[str, Any]) -> Tuple[float, str]:
    published = row["government_yield"]
    if published is None:
        us = data["currencies"]["USD"]
        us_rate, _ = _risk_free(us, data)
        rate = _rounded((1.0 + us_rate) * (1.0 + row["inflation"]) / (1.0 + us["inflation"]) - 1.0)
        growth = data["growth"]
        return rate, (
            f"Risk-free rate {rate:.2%}: our sources have no published 10-year yield for {row['country']}, so this is the "
            f"US dollar rate of {us_rate:.2%} adjusted for long-run inflation of {row['inflation']:.1%} there and "
            f"{us['inflation']:.1%} in the United States ({growth['source']}, {_when(growth['date'])})."
        )
    risk = _rounded(row["default_spread"])
    rate = _rounded(_rounded(published["value"]) - risk)
    seen = f"{'on' if len(published['date']) == 10 else 'in'} {_when(published['date'])}"
    less = ""
    if risk:
        source = data["country_risk"]
        less = (f", less {risk:.2%} for the risk that the government does not pay "
                f"({source['source']}, {_when(source['date'])})")
    return rate, (
        f"Risk-free rate {rate:.2%}: the 10-year government bond of {row['country']} yielded "
        f"{_rounded(published['value']):.2%} {seen} ({published['source']}){less}."
    )


def _equity_premium(row: Dict[str, Any], data: Dict[str, Any]) -> Tuple[float, str]:
    mature, country = data["mature_market_premium"], data["country_risk"]
    base, added = _rounded(mature["value"]), _rounded(row["country_risk_premium"])
    rate, start = _rounded(base + added), f"{base:.2%} for shares in a mature market on {_when(mature['date'])}"
    if not added:
        return rate, (f"Equity risk premium {rate:.2%}: {start}; {row['country']} adds nothing for country risk "
                      f"({country['source']}, {_when(country['date'])}).")
    return rate, (f"Equity risk premium {rate:.2%}: {start}, plus {added:.2%} for country risk in {row['country']}, "
                  f"{_when(country['date'])} ({country['source']}).")


def _long_run_growth(row: Dict[str, Any], risk_free: float, data: Dict[str, Any]) -> Tuple[float, str]:
    source = data["growth"]
    economy = _rounded((1.0 + row["inflation"]) * (1.0 + row["real_growth"]) - 1.0)
    parts = f"{row['inflation']:.1%} inflation and {row['real_growth']:.1%} real growth"
    cited = f"({source['source']}, {_when(source['date'])})"
    if economy <= risk_free:
        return economy, (f"Long-run growth {economy:.2%} a year: {parts} forecast for {row['economy']} "
                         f"in {source['year']} {cited}.")
    return risk_free, (f"Long-run growth {risk_free:.2%} a year, held at the risk-free rate: {row['economy']} is forecast "
                       f"to grow faster, with {parts} in {source['year']} {cited}.")


def _oldest(row: Dict[str, Any], data: Dict[str, Any]) -> date:
    yields = row["government_yield"] or data["currencies"]["USD"]["government_yield"]
    return min(_day(source["date"]) for source in (yields, data["mature_market_premium"], data["country_risk"], data["growth"]))


def market_inputs(currency: Optional[str], today: Optional[date] = None) -> MarketInputs:
    """The rates for a company whose accounts are in this currency."""
    return rates_from(published_figures(), currency, today)


def rates_from(data: Dict[str, Any], currency: Optional[str], today: Optional[date] = None) -> MarketInputs:
    code = str(currency or "").strip().upper()
    row = data["currencies"].get(code)
    if row is None:
        raise NoPublishedRates(f"There are no published rates on file for {code or 'a company without a currency'}.")
    risk_free, risk_free_note = _risk_free(row, data)
    premium, premium_note = _equity_premium(row, data)
    growth, growth_note = _long_run_growth(row, risk_free, data)
    old = ((today or date.today()) - _oldest(row, data)).days > MAX_AGE_DAYS
    return MarketInputs(risk_free, premium, growth,
                        (risk_free_note, premium_note, growth_note, *([OLD_FIGURES] if old else [])))
