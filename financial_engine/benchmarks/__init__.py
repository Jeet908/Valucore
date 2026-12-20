"""Industry benchmarks from Aswath Damodaran's public datasets.

Every value comes from financial_engine/benchmarks/damodaran.json, which
scripts/build_damodaran_benchmarks.py builds from the published files and stamps
with each file's URL, SHA-256 and update date. A sector this module cannot match
to a Damodaran industry gets no benchmark: never a default.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Optional

_DATA_FILE = Path(__file__).with_name("damodaran.json")

# Damodaran's "Total Market" rows mix banks and insurers into working capital, so they
# are never offered as a benchmark.
_EXCLUDED = {"total market", "total market (without financials)", "grand total"}

# Keyword -> Damodaran industry, checked in order; the first keyword found in the
# sector text wins. Sectors that name a Damodaran industry exactly match it directly.
_SECTOR_KEYWORDS: tuple[tuple[str, str], ...] = (
    ("semiconductor", "Semiconductor"),
    ("ai hardware", "Semiconductor"),
    ("software", "Software (System & Application)"),
    ("saas", "Software (System & Application)"),
    ("cloud", "Software (System & Application)"),
    ("internet", "Software (Internet)"),
    ("technology", "Software (System & Application)"),
    ("it services", "Computer Services"),
    ("consult", "Business & Consumer Services"),
    ("advisory", "Business & Consumer Services"),
    ("pharma", "Drugs (Pharmaceutical)"),
    ("biotech", "Drugs (Biotechnology)"),
    ("healthcare", "Drugs (Pharmaceutical)"),
    ("food", "Food Processing"),
    ("consumer", "Household Products"),
    ("bank", "Banks (Regional)"),
    ("insurance", "Insurance (General)"),
    ("financ", "Financial Svcs. (Non-bank & Insurance)"),
    ("aerospace", "Aerospace/Defense"),
    ("defence", "Aerospace/Defense"),
    ("defense", "Aerospace/Defense"),
    ("manufactur", "Machinery"),
    ("industrial", "Machinery"),
    ("chemical", "Chemical (Diversified)"),
    ("steel", "Steel"),
    ("telecom", "Telecom. Services"),
    ("retail", "Retail (General)"),
    ("auto", "Auto & Truck"),
    ("power", "Power"),
    ("utility", "Utility (General)"),
    ("oil", "Oil/Gas (Integrated)"),
    ("real estate", "Real Estate (General/Diversified)"),
)

_REGION_ALIASES = {
    "US": "US", "USA": "US", "UNITED_STATES": "US",
    "INDIA": "INDIA", "IN": "INDIA",
    "UK_EU": "UK_EU", "UK": "UK_EU", "EU": "UK_EU", "EUROPE": "UK_EU",
    "APAC": "APAC", "GLOBAL": "APAC",
    # Country and area codes the earlier mesh lookup accepted.
    "NORTH_AMERICA": "US", "IND": "INDIA",
    "GB": "UK_EU", "EUR": "UK_EU", "DE": "UK_EU", "FR": "UK_EU", "CH": "UK_EU", "NL": "UK_EU",
    "ASIA": "APAC", "JP": "APAC", "JAPAN": "APAC", "HK": "APAC", "HONG KONG": "APAC",
    "CN": "APAC", "CHINA": "APAC", "HK_CN": "APAC", "SG": "APAC", "SINGAPORE": "APAC",
    "AU": "APAC", "AUS": "APAC", "AUSTRALIA": "APAC",
}


@lru_cache(maxsize=1)
def dataset() -> Dict[str, Any]:
    return json.loads(_DATA_FILE.read_text(encoding="utf-8"))


_EUROPE_CURRENCIES = {"GBP", "EUR", "CHF", "DKK", "SEK", "NOK", "PLN"}


def region_for_currency(currency: Optional[str]) -> str:
    """The benchmark region for a reporting currency (APAC uses Damodaran's Global sample)."""
    code = str(currency or "").strip().upper()
    if code == "USD":
        return "US"
    if code == "INR":
        return "INDIA"
    if code in _EUROPE_CURRENCIES:
        return "UK_EU"
    return "APAC"


def _normalise_region(value: str) -> str:
    return "_".join(str(value or "").strip().upper().split())


_REGION_ALIASES = {_normalise_region(k): v for k, v in _REGION_ALIASES.items()}


def region_key(region: Optional[str]) -> Optional[str]:
    return _REGION_ALIASES.get(_normalise_region(region))


def match_industry(sector: Optional[str], industries: Dict[str, Any]) -> Optional[str]:
    text = str(sector or "").strip().lower()
    # Whole-market aggregates are never a benchmark, by exact name or by keyword.
    if not text or text in _EXCLUDED:
        return None
    for name in industries:
        if name.lower() == text and name.lower() not in _EXCLUDED:
            return name
    for keyword, industry in _SECTOR_KEYWORDS:
        if keyword in text and industry in industries:
            return industry
    return None


def industry_benchmark(region: Optional[str], sector: Optional[str]) -> Optional[Dict[str, Any]]:
    """The Damodaran industry figures for a region and sector, with their source; None if unmatched."""
    data = dataset()
    key = region_key(region)
    reg = data["regions"].get(key) if key else None
    if not reg:
        return None
    industry = match_industry(sector, reg["industries"])
    if not industry:
        return None
    return {
        "region": key,
        "sample": reg["sample"],
        "industry": industry,
        "as_of_date": reg["updated"],
        "source": f"{data['source']} ({reg['sample']}, updated {reg['updated']})",
        "source_page": data["source_page"],
        "method": data["method"],
        "files": reg["files"],
        **reg["industries"][industry],
    }


def usd_cost_of_capital_inputs() -> Dict[str, Any]:
    """Damodaran's own US-dollar risk-free rate and equity risk premium, from the US EVA file."""
    us = dataset()["regions"]["US"]
    return {
        "risk_free_rate": us["usd_risk_free_rate"],
        "equity_risk_premium": us["usd_equity_risk_premium"],
        "as_of_date": us["updated"],
        "source": us["files"]["EVA"]["url"],
    }
