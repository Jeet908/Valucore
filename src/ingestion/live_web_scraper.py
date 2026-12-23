"""
live_web_scraper.py — Zero-Touch Autonomous Financial Statement Scraper & Auto-Adapter.
Extracts 4-5 years of real-world multi-statement financial filings from free public web sources
(Yahoo Finance API, SEC EDGAR XBRL, Screener.in, yfinance) across global and Indian markets.
Generates:
  1. client_inbox/<Ticker>_Live_Scraped.xlsx (Multi-tab client workbook)
  2. inputs/<ticker>_live_config.json (financial_engine standard configuration schema)
"""

from __future__ import annotations

import json
import logging
import math
import os
import random
import re
import tempfile
import urllib.request
import urllib.parse
from difflib import SequenceMatcher
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

import time
from src.ingestion import market_beta
from src.ingestion.statement_lines import is_financial_company, total_sales
from src.ingestion.yahoo_quote import fetch_quote_info
from src.observability.telemetry import (
    record_schema_drift,
    record_scraper_latency,
    trace_span,
)


def detect_schema_drift(
    available_tags: List[str],
    required_tags: Optional[List[str]] = None,
    source_system: str = "SEC_EDGAR_XBRL",
) -> List[str]:
    """
    Scans ingested table headers or XBRL concept names against mandated
    financial reporting line items. Increments OTel schema drift counter
    if any critical tag is missing.
    """
    if required_tags is None:
        required_tags = [
            "revenue",
            "operating_income",
            "total_assets",
            "total_liabilities",
            "stockholders_equity",
            "operating_cash_flow",
        ]

    normalized_available = {re.sub(r"[^a-z0-9]", "", str(t).casefold()) for t in available_tags}
    missing: List[str] = []

    for req in required_tags:
        req_norm = re.sub(r"[^a-z0-9]", "", req.casefold())
        if not any(req_norm in avail for avail in normalized_available):
            missing.append(req)
            record_schema_drift(
                source_system=source_system,
                missing_tag=req,
                details=f"Mandatory tag '{req}' missing from upstream source response",
            )

    return missing


logger = logging.getLogger(__name__)

# Live fetches tried for a "random company" request before using cached filings.
MAX_RANDOM_FETCHES = 3


class LiveDataUnavailable(RuntimeError):
    """No real filings could be fetched for a listed company, and none are cached.

    Raised instead of valuing the company on typed-in or borrowed figures.
    """

    code = "live_data_unavailable"
    lasting_reason = ""  # what to tell the user when trying again cannot help


class SpendingNotReported(LiveDataUnavailable):
    """The accounts leave out capital spending, as some insurers' and property companies' do.

    Taking it as zero would value the company as if it never replaced anything.
    """

    code = "spending_not_reported"
    lasting_reason = (
        "This company does not say in its accounts what it spends on buildings and equipment, "
        "so its cash flows cannot be forecast and no valuation was run."
    )


class FinancialCompany(LiveDataUnavailable):
    """A bank, lender or insurer reached the model for ordinary companies.

    That model takes borrowing as finance and the rest as trading, which for these is the wrong
    way round. Those the catalogue marks as banks are valued on their equity instead.
    """

    code = "financial_company"
    lasting_reason = (
        "This is a bank, lender or insurer. Our model for ordinary companies would give it a wrong value, "
        "so no valuation was run."
    )


# Listed companies offered per domain. Identity and valuation assumptions only: the
# financial statements, price and share count always come from the live source.
DOMAIN_CATALOG: Dict[str, List[Dict[str, Any]]] = {
    "Indian IT & Defence": [
        {
            "ticker": "BEL.NS",
            "name": "Bharat Electronics Limited",
            "currency": "INR",
            "currency_unit": "INR crore",
            "shares_unit": "crore",
            "exchange": "NSE",
            "industry": "Aerospace & Defence Electronics",
            "beta": 0.85,
            "risk_free_rate": 0.068,
            "equity_risk_premium": 0.065,
            "terminal_growth_rate": 0.055,
            "exit_multiple_ev_ebitda": 32.0,
            "debt_weight": 0.05,
        },
        {
            "ticker": "HAL.NS",
            "name": "Hindustan Aeronautics Limited",
            "currency": "INR",
            "currency_unit": "INR crore",
            "shares_unit": "crore",
            "exchange": "NSE",
            "industry": "Military Aircraft & Defence Manufacturing",
            "beta": 0.90,
            "risk_free_rate": 0.068,
            "equity_risk_premium": 0.065,
            "terminal_growth_rate": 0.060,
            "exit_multiple_ev_ebitda": 28.0,
            "debt_weight": 0.02,
        }
    ],
    "US AI & Cloud Semiconductors": [
        {
            "ticker": "NVDA",
            "name": "NVIDIA Corporation",
            "currency": "USD",
            "currency_unit": "USD billion",
            "shares_unit": "billion",
            "exchange": "NASDAQ",
            "industry": "AI Accelerated Computing & Semiconductors",
            "beta": 1.65,
            "risk_free_rate": 0.044,
            "equity_risk_premium": 0.055,
            "terminal_growth_rate": 0.040,
            "exit_multiple_ev_ebitda": 30.0,
            "debt_weight": 0.05,
        },
        {
            "ticker": "AMD",
            "name": "Advanced Micro Devices Inc",
            "currency": "USD",
            "currency_unit": "USD billion",
            "shares_unit": "billion",
            "exchange": "NASDAQ",
            "industry": "High-Performance Computing & AI Silicon",
            "beta": 1.55,
            "risk_free_rate": 0.044,
            "equity_risk_premium": 0.055,
            "terminal_growth_rate": 0.035,
            "exit_multiple_ev_ebitda": 22.0,
            "debt_weight": 0.04,
        }
    ],
    "Global FinTech & SaaS": [
        {
            "ticker": "CRM",
            "name": "Salesforce Inc",
            "currency": "USD",
            "currency_unit": "USD billion",
            "shares_unit": "billion",
            "exchange": "NYSE",
            "industry": "Enterprise Cloud CRM & Agentic Workflow AI",
            "beta": 1.15,
            "risk_free_rate": 0.044,
            "equity_risk_premium": 0.055,
            "terminal_growth_rate": 0.035,
            "exit_multiple_ev_ebitda": 20.0,
            "debt_weight": 0.08,
        }
    ],
    "Indian FMCG & Consumer": [
        {
            "ticker": "TATACONSUM.NS",
            "name": "Tata Consumer Products Limited",
            "currency": "INR",
            "currency_unit": "INR crore",
            "shares_unit": "crore",
            "exchange": "NSE",
            "industry": "Packaged Foods, Beverages & Consumer Staples",
            "beta": 0.75,
            "risk_free_rate": 0.068,
            "equity_risk_premium": 0.065,
            "terminal_growth_rate": 0.055,
            "exit_multiple_ev_ebitda": 26.0,
            "debt_weight": 0.10,
        }
    ],
    "Clean Energy & EV": [
        {
            "ticker": "TSLA",
            "name": "Tesla Inc",
            "currency": "USD",
            "currency_unit": "USD billion",
            "shares_unit": "billion",
            "exchange": "NASDAQ",
            "industry": "Electric Vehicles & Clean Energy Storage",
            "beta": 1.95,
            "risk_free_rate": 0.044,
            "equity_risk_premium": 0.055,
            "terminal_growth_rate": 0.040,
            "exit_multiple_ev_ebitda": 25.0,
            "debt_weight": 0.05,
        }
    ],
    "Healthcare & BioPharma": [
        {
            "ticker": "LLY",
            "name": "Eli Lilly and Company",
            "currency": "USD",
            "currency_unit": "USD billion",
            "shares_unit": "billion",
            "exchange": "NYSE",
            "industry": "Pharmaceuticals & Biotechnology",
            "beta": 0.80,
            "risk_free_rate": 0.044,
            "equity_risk_premium": 0.055,
            "terminal_growth_rate": 0.035,
            "exit_multiple_ev_ebitda": 22.0,
            "debt_weight": 0.10,
        }
    ]
}


MAX_WORKING_CAPITAL_DAYS = 730.0
MODELLED_SOURCE = "Modelled from headline figures, not reported statements"

# What the cache may hold: figures and identity from the source. Valuation assumptions
# belong to the request that values the company, so they are never saved or reused.
FILING_KEYS = (
    "ticker", "name", "currency", "currency_unit", "shares_unit", "exchange", "industry", "sector",
    "shares_outstanding", "current_market_price", "market_cap", "beta", "beta_source", "years", "historicals", "data_source",
    "sales_source",
)
# The only values an assumed beta could take in files saved before `_beta_reported` existed.
ASSUMED_BETAS = {1.0} | {company["beta"] for companies in DOMAIN_CATALOG.values() for company in companies}


def latest_days(balances: List[float], flows: List[float]) -> float:
    """Days of flow held in the latest balance (balance / flow * 365), 0 when undefined."""
    if not balances or not flows:
        return 0.0
    flow = float(flows[-1] or 0.0)
    if flow <= 1e-6:
        return 0.0
    days = max(0.0, float(balances[-1] or 0.0)) / flow * 365.0
    return round(min(MAX_WORKING_CAPITAL_DAYS, days), 1)


def split_payables(histories: Dict[str, List[float]]) -> Dict[str, List[float]]:
    """Keep supplier bills as payables and move everything else owed, except debt, to other liabilities.

    Filings arrive, and older cache files are saved, with every non-debt liability under payables.
    Forecast as days of cost, amounts such as deferred revenue or tax due then look like supplier
    bills being paid off or run up. With no cost of sales there are no days to forecast from, so the
    bills are kept with the rest.
    """
    if "other_liabilities" in histories or "reported_accounts_payable" not in histories:
        return histories
    owed = histories["payables"]
    has_costs = histories["cogs"][-1] > 0
    bills = [min(bill, total) if has_costs else 0.0 for bill, total in zip(histories["reported_accounts_payable"], owed)]
    return {**histories, "payables": bills, "other_liabilities": [round(t - b, 6) for t, b in zip(owed, bills)]}


def split_fixed_assets(histories: Dict[str, List[float]]) -> Dict[str, List[float]]:
    """Keep what wears out as fixed assets and move goodwill, investments and the rest to other assets.

    Filings arrive, and older cache files are saved, with every asset but cash, receivables and
    inventory under fixed assets. Depreciating and replacing that whole line would treat goodwill or
    an investment as machinery. Older files do not say how much of it is patents, so there only
    property and equipment is kept.
    """
    if "other_assets" in histories or "reported_net_ppe" not in histories:
        return histories
    owned, equipment = histories["net_fixed_assets"], histories["reported_net_ppe"]
    patents = histories.get("reported_intangibles") or [0.0] * len(owned)
    wearing = [min(total, max(0.0, e + p)) for total, e, p in zip(owned, equipment, patents)]
    return {**histories, "net_fixed_assets": wearing, "other_assets": [round(t - w, 6) for t, w in zip(owned, wearing)]}


def split_filing(histories: Dict[str, List[float]]) -> Dict[str, List[float]]:
    return split_fixed_assets(split_payables(histories))


def yearly_wear(depreciation: List[float], fixed_assets: List[float]) -> Tuple[float, float]:
    """Share of fixed assets that wears out in a year, and depreciation those assets cannot explain.

    All years count together against the average of opening and closing balances, because one large
    purchase makes a single year's rate meaningless.
    """
    worn = sum(depreciation[1:])
    held = sum((opening + closing) / 2.0 for opening, closing in zip(fixed_assets, fixed_assets[1:]))
    rate = min(1.0, worn / held) if held > 0 else 0.0
    return rate, worn - rate * held


class LiveWebScraper:
    """
    Autonomous multi-source financial scraper and dual-format output generator.
    """

    def __init__(self, output_inbox: str | None = None, output_inputs: str | None = None, cache_dir: str | Path | None = None):
        # Env overrides let deployments (and the test suite) keep generated files out of the repo.
        self.output_inbox = Path(output_inbox or os.environ.get("VALUCORE_INBOX_DIR", "client_inbox"))
        self.output_inputs = Path(output_inputs or os.environ.get("VALUCORE_INPUTS_DIR", "inputs"))
        self.live_cache_dir = Path(cache_dir) if cache_dir else self.output_inputs / "live_cache"
        self.output_inbox.mkdir(parents=True, exist_ok=True)
        self.output_inputs.mkdir(parents=True, exist_ok=True)
        self.live_cache_dir.mkdir(parents=True, exist_ok=True)

    def _cache_path_for(self, ticker: str) -> Path:
        safe = re.sub(r"[^A-Za-z0-9._-]", "_", ticker.strip().upper())
        return self.live_cache_dir / f"{safe}.json"

    def _load_cached_company(self, ticker: str, max_age_hours: float = 168.0) -> Optional[Dict[str, Any]]:
        path = self._cache_path_for(ticker)
        if not path.is_file():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict) or "historicals" not in payload:
                return None
            cached_ts = float(payload.get("_cached_epoch", 0.0))
            if max_age_hours > 0 and cached_ts > 0 and (time.time() - cached_ts) > max_age_hours * 3600.0:
                return None
            data = {k: payload[k] for k in FILING_KEYS if k in payload}
            data["historicals"] = split_filing(data["historicals"])
            if not payload.get("_beta_reported") and data.get("beta") in ASSUMED_BETAS:
                del data["beta"]
            if "beta" in data and not data.get("beta_source"):  # saved before betas were measured
                published = market_beta.reported_beta(ticker, data.pop("beta"))
                if published:
                    data.update(beta=published.value, beta_source=published.source)
            fetched = datetime.fromtimestamp(cached_ts, timezone.utc).strftime("%Y-%m-%d") if cached_ts > 0 else "an unrecorded date"
            data["data_source"] = f"Yahoo Finance annual statements and quote, fetched {fetched}"
            return data
        except Exception:
            return None

    def _save_cached_company(self, ticker: str, company_data: Dict[str, Any]) -> None:
        """Save filings for reuse. Jobs share this folder, so a reader must never see half a file."""
        borrowed = {"beta", "beta_source"} if company_data.get("beta_is_assumed") else set()
        payload = {k: company_data[k] for k in FILING_KEYS if k in company_data and k not in borrowed}
        payload["_beta_reported"] = "beta" in payload
        payload["_cached_epoch"] = time.time()
        tmp_name = None
        try:
            with tempfile.NamedTemporaryFile(
                "w", encoding="utf-8", dir=self.live_cache_dir, suffix=".tmp", delete=False
            ) as tmp:
                tmp_name = tmp.name
                json.dump(payload, tmp, indent=2)
            os.replace(tmp_name, self._cache_path_for(ticker))
        except Exception as exc:
            logger.warning("Could not cache filings for %s: %s", ticker, exc)
            if tmp_name:
                try:
                    Path(tmp_name).unlink(missing_ok=True)
                except OSError as cleanup_exc:
                    logger.warning("Could not remove %s: %s", tmp_name, cleanup_exc)

    @staticmethod
    def _with_assumptions(candidate: Dict[str, Any], filings: Dict[str, Any]) -> Dict[str, Any]:
        """Value cached filings on this request's own assumptions, as a live fetch would."""
        company = {"beta": 1.0, **candidate, **filings, "beta_is_assumed": "beta" not in filings}
        return LiveWebScraper._disclose_sources(company)

    @staticmethod
    def _disclose_sources(company: Dict[str, Any]) -> Dict[str, Any]:
        """State in the source line where beta came from, and any figure the source did not give."""
        beta = market_beta.assumed_beta(company["beta"]).source if company.get("beta_is_assumed") else company.get("beta_source")
        notes = [note for note in (beta, company.get("sales_source")) if note]
        return {**company, "data_source": ". ".join([company["data_source"], *notes])}

    def _live_or_cached(self, candidate: Dict[str, Any]) -> Dict[str, Any]:
        """Fetch real statements, or reuse ones fetched earlier. Never invents figures."""
        ticker = candidate["ticker"]
        try:
            company = self._extract_live_company(candidate)
        except FinancialCompany:
            raise
        except Exception as exc:
            logger.warning("Live fetch failed for %s: %s", ticker, exc)
            cached = self._load_cached_company(ticker, max_age_hours=0)
            if cached is None and isinstance(exc, SpendingNotReported):
                raise
            if cached is None:
                raise LiveDataUnavailable(f"No live or cached filings are available for {ticker}.") from exc
            return self._with_assumptions(candidate, cached)
        self._save_cached_company(ticker, company)
        return self._disclose_sources(company)

    def _bank_or_company(self, candidate: Dict[str, Any]) -> Dict[str, Any]:
        """Real accounts, read as a bank's where the catalogue says the company is one."""
        from src.datalake.catalog_store import institutional_catalog
        from src.datalake.hydrator import entity_hydrator
        from src.datalake.schemas import ModelArchetype

        entity = institutional_catalog.get(candidate["ticker"])
        if entity is None or entity.model_archetype != ModelArchetype.BANK_FI:
            return self._live_or_cached(candidate)
        bank = entity_hydrator.hydrate(entity)
        return {**bank.company_data, "data_tier": bank.data_tier}

    def _first_available(self, candidates: List[Dict[str, Any]], any_cached: bool = False) -> Dict[str, Any]:
        """Return the first candidate with real data, trying only a few live fetches."""
        for candidate in candidates[:MAX_RANDOM_FETCHES]:
            try:
                return self._bank_or_company(candidate)
            except LiveDataUnavailable:
                continue
        remaining = list(candidates[MAX_RANDOM_FETCHES:])
        if any_cached:
            remaining += [self._identity_candidate(path.stem, None) for path in sorted(self.live_cache_dir.glob("*.json"))]
        for candidate in remaining:
            cached = self._load_cached_company(candidate["ticker"], max_age_hours=0)
            if cached is not None:
                return self._with_assumptions(candidate, cached)
        raise LiveDataUnavailable("No live or cached filings are available for this selection.")

    @classmethod
    def _identity_candidate(cls, ticker: str, champ: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        """Describe a company by identity only, with its own currency's CAPM defaults."""
        champ = champ or {}
        is_in = ticker.endswith((".NS", ".BO")) or champ.get("currency") == "INR"
        currency = champ.get("currency") or ("INR" if is_in else "USD")
        return {
            "ticker": ticker,
            "name": champ.get("name", ticker),
            "currency": currency,
            "exchange": champ.get("exchange", "NSE" if is_in else "NASDAQ"),
            "industry": f"{champ.get('sector', '')} - {champ.get('sub_industry', '')}".strip(" -"),
        }

    @staticmethod
    def _capm_defaults(currency: str) -> Tuple[float, float, float]:
        """Returns sovereign (risk_free_rate, equity_risk_premium, terminal_growth_rate) by currency."""
        curr_code = str(currency or "USD").upper()
        table = {
            "USD": (0.042, 0.048, 0.025),
            "INR": (0.068, 0.060, 0.045),
            "EUR": (0.024, 0.052, 0.020),
            "GBP": (0.0425, 0.052, 0.022),
            "CHF": (0.0065, 0.048, 0.015),
            "JPY": (0.0105, 0.052, 0.012),
            "CAD": (0.033, 0.049, 0.022),
            "AUD": (0.043, 0.050, 0.025),
            "SGD": (0.029, 0.050, 0.022),
            "HKD": (0.037, 0.055, 0.025),
            "CNY": (0.021, 0.062, 0.032),
            "TWD": (0.016, 0.054, 0.022),
            "KRW": (0.030, 0.056, 0.022),
            "DKK": (0.023, 0.050, 0.020),
            "SEK": (0.024, 0.050, 0.020),
            "SAR": (0.046, 0.056, 0.028),
            "AED": (0.045, 0.055, 0.028),
            "BRL": (0.115, 0.075, 0.040),
        }
        return table.get(curr_code, (0.042, 0.052, 0.025))

    def discover_and_extract(
        self,
        domain: Optional[str] = None,
        market: str = "random",
        ticker: Optional[str] = None,
        entity_id: Optional[str] = None,
        _skip_datalake: bool = False,
    ) -> Tuple[Dict[str, Any], Path, Path]:
        """
        Discovers a live company by entity_id, domain, or exact ticker, extracts statements, and exports
        both client .xlsx workbook and engine .json config.
        """
        t0 = time.time()
        with trace_span("scraper.discover_and_extract", {"domain": str(domain), "market": str(market), "ticker": str(ticker), "entity_id": str(entity_id)}):
            company_data = None
            chosen_domain = None

            # Path 0: Institutional Data Lake Resolution (Big-4 Advisory, Global Banks, Fortune 500)
            lookup_key = (entity_id or "").strip() or (ticker or "").strip()
            if lookup_key and not _skip_datalake:
                try:
                    from src.datalake.catalog_store import institutional_catalog
                    from src.datalake.hydrator import entity_hydrator
                    from src.datalake.schemas import ModelArchetype

                    ent = institutional_catalog.get(lookup_key)
                    in_domain_catalog = any(
                        item["ticker"].upper() == lookup_key.upper()
                        for d_list in DOMAIN_CATALOG.values()
                        for item in d_list
                    )
                    if ent is not None and (
                        entity_id is not None
                        or ent.model_archetype in {ModelArchetype.BANK_FI, ModelArchetype.ADVISORY_PARTNERSHIP}
                        or ("fortune500" in ent.universe_tags and not in_domain_catalog)
                    ):
                        hydrated = entity_hydrator.hydrate(ent, cache_dir=self.live_cache_dir)
                        raw = hydrated.company_data
                        curr_str = str(raw.get("currency", ent.currency)).upper()
                        def_rf, def_erp, def_tgr = self._capm_defaults(curr_str)
                        if "historicals" in raw and "years" in raw:
                            company_data = dict(raw)
                        else:
                            hist_keys = [
                                "revenue", "cogs", "employee_costs", "other_expenses", "depreciation",
                                "interest", "tax", "dividends", "cash", "receivables", "inventory",
                                "net_fixed_assets", "other_assets", "payables", "debt", "other_liabilities",
                                "share_capital", "retained_earnings", "capex",
                            ]
                            hist_dict = {k: list(raw[k]) for k in hist_keys if k in raw and isinstance(raw[k], list)}
                            synth_in = {
                                "name": raw.get("name", ent.name),
                                "ticker": raw.get("ticker") or ent.entity_id,
                                "exchange": raw.get("exchange") or ent.exchange or "Private Partnership",
                                "industry": f"{ent.gics_sector} - {ent.sub_industry}".strip(" -"),
                                "sector": ent.gics_sector,
                                "currency": curr_str,
                                "currency_unit": raw.get("currency_unit", f"{curr_str} Billions"),
                                "shares_unit": raw.get("shares_unit", "Billions"),
                                "standard": raw.get("standard", ent.accounting_standard),
                                "fy_end_month": raw.get("fy_end_month", 3 if ent.region == "INDIA" else 12),
                                "current_market_price": float(raw.get("current_market_price") or 0.0),
                                "shares_outstanding": float(raw.get("shares_outstanding") or 1.0),
                                "market_cap": float(ent.market_cap_usd or ent.annual_revenue_usd or 50.0),
                                "beta": float(raw.get("beta") or 1.0),
                                "risk_free_rate": def_rf,
                                "equity_risk_premium": def_erp,
                                "terminal_growth_rate": def_tgr,
                                "exit_multiple_ev_ebitda": 14.0,
                                "years": raw.get("years", ["FY23A", "FY24A", "FY25A"]),
                                "historicals": hist_dict,
                            }
                            company_data = self._synthesize_canonical_company(synth_in)
                        company_data["entity_id"] = ent.entity_id
                        company_data["is_public"] = bool(raw.get("is_public", ent.is_public))
                        company_data["model_archetype"] = ent.model_archetype.value
                        company_data["entity_type"] = ent.entity_type.value
                        company_data["valuation_basis"] = raw.get("valuation_basis", ent.valuation_basis)
                        company_data["data_source"] = raw.get("data_source", ent.data_source)
                        company_data["data_tier"] = hydrated.data_tier
                        if "bank_metrics" in raw:
                            company_data["bank_metrics"] = raw["bank_metrics"]
                        if "advisory_metrics" in raw:
                            company_data["advisory_metrics"] = raw["advisory_metrics"]
                        if ent.peer_tickers:
                            company_data["peer_tickers"] = list(ent.peer_tickers)
                        if not company_data["is_public"]:
                            company_data["current_market_price"] = 0.0
                        chosen_domain = ent.gics_sector
                except LiveDataUnavailable:
                    raise
                except Exception as exc:
                    logger.debug("Data Lake resolution fallback for '%s': %s", lookup_key, exc)

            # Path A: Explicit Ticker Query (e.g. AAPL, NVDA, TCS.NS, BEL.NS)
            if ticker and ticker.strip():
                clean_ticker = ticker.strip().upper()
                for d_name, d_list in DOMAIN_CATALOG.items():
                    for item in d_list:
                        if item["ticker"].upper() == clean_ticker or item["ticker"].replace(".NS", "").upper() == clean_ticker:
                            chosen_domain = d_name
                            company_data = self._live_or_cached(item)
                            break
                    if company_data:
                        break

                if company_data is None:
                    try:
                        from src.ingestion.market_universe import market_universe
                        champ = next((c for c in market_universe.get_top_100() if c["ticker"].upper() == clean_ticker or c["ticker"].replace(".NS", "").upper() == clean_ticker), None)
                    except Exception:
                        champ = None

                    chosen_domain = self._resolve_domain(champ["sector"]) if champ and "sector" in champ else "Listed company"
                    company_data = self._live_or_cached(self._identity_candidate(clean_ticker, champ))

            # Path B: Sector / Domain Query (First check live Top-100 GICS sector universe)
            if company_data is None:
                market_filter = (market or "random").lower()
                if market_filter not in {"india", "us", "global", "random"}:
                    raise ValueError(f"Unsupported market '{market}'.")

                gics_sector = self._match_gics_sector(domain)
                all_sectors = bool(domain) and domain.strip().casefold().startswith("all global sectors")
                if gics_sector is not None or all_sectors:
                    try:
                        from src.ingestion.market_universe import market_universe
                        pool_champs = market_universe.get_top_100(sector=gics_sector, limit=100)
                        if market_filter == "india":
                            pool_champs = [c for c in pool_champs if str(c.get("ticker", "")).endswith(".NS")]
                        elif market_filter == "us":
                            pool_champs = [c for c in pool_champs if not str(c.get("ticker", "")).endswith(".NS")]
                        if pool_champs:
                            random.shuffle(pool_champs)
                            company_data = self._first_available(
                                [self._identity_candidate(c["ticker"], c) for c in pool_champs],
                                any_cached=all_sectors and market_filter in {"random", "global"},
                            )
                            chosen_domain = gics_sector or "All sectors"
                    except LiveDataUnavailable:
                        raise
                    except Exception as exc:
                        logger.warning("Top-100 selection failed for '%s': %s", domain, exc)
                        company_data = None

            if company_data is None:
                chosen_domain = self._resolve_domain(domain)
                candidates = list(DOMAIN_CATALOG[chosen_domain])
                if market_filter == "india":
                    candidates = [c for c in candidates if c["ticker"].endswith(".NS")]
                elif market_filter == "us":
                    candidates = [c for c in candidates if not c["ticker"].endswith(".NS")]
                if not candidates:
                    raise ValueError(f"No {market_filter} companies are listed for '{chosen_domain}'.")

                random.shuffle(candidates)
                company_data = self._first_available(candidates)

            slug_base = str(company_data.get("ticker") or company_data.get("entity_id") or "entity")
            ticker_slug = slug_base.replace(".NS", "").replace(":", "_").lower()

            # 3. Export Multi-Tab Excel Workbook into client_inbox
            xlsx_filename = f"{slug_base.replace('.', '_').replace(':', '_')}_Live_Scraped.xlsx"
            xlsx_path = self.output_inbox / xlsx_filename
            self._export_excel_workbook(company_data, str(xlsx_path))

            # 4. Generate & Calibrate engine config into inputs/
            json_filename = f"{ticker_slug}_live_config.json"
            json_path = self.output_inputs / json_filename
            config_data = self._build_engine_config(company_data)
            with open(json_path, "w", encoding="utf-8") as f:
                json.dump(config_data, f, indent=2)

            latency_ms = (time.time() - t0) * 1000.0
            record_scraper_latency(latency_ms, {"ticker": company_data["ticker"], "domain": chosen_domain})

            return company_data, xlsx_path, json_path

    @staticmethod
    def _match_gics_sector(domain: Optional[str]) -> Optional[str]:
        if not domain or not domain.strip():
            return None
        query = domain.strip().casefold()
        gics_names = [
            "Information Technology",
            "Financials",
            "Health Care",
            "Consumer Discretionary",
            "Communication Services",
            "Industrials",
            "Consumer Staples",
            "Energy",
            "Materials",
            "Utilities",
            "Real Estate",
        ]
        for name in gics_names:
            if name.casefold() in query or query in name.casefold():
                return name
        return None

    @staticmethod
    def _resolve_domain(domain: Optional[str]) -> str:
        domains = list(DOMAIN_CATALOG)
        if not domain or domain.strip().casefold() in {
            "any", "random", "all", "any random domain", "all global sectors",
            "all global sectors (top 100 benchmark champions)"
        }:
            return random.choice(domains)

        query = domain.strip().casefold()

        # Direct GICS standard sector mapping
        GICS_MAPPING = {
            "information technology": "US AI & Cloud Semiconductors",
            "technology": "US AI & Cloud Semiconductors",
            "financials": "Global FinTech & SaaS",
            "health care": "Healthcare & BioPharma",
            "healthcare": "Healthcare & BioPharma",
            "consumer discretionary": "Clean Energy & EV",
            "communication services": "US AI & Cloud Semiconductors",
            "industrials": "Indian IT & Defence",
            "consumer staples": "Indian FMCG & Consumer",
            "energy": "Clean Energy & EV",
            "materials": "Indian IT & Defence",
            "utilities": "Clean Energy & EV",
            "real estate": "Global FinTech & SaaS",
        }
        for gics_key, cat_val in GICS_MAPPING.items():
            if gics_key in query:
                return cat_val

        exact = next((name for name in domains if name.casefold() == query), None)
        if exact:
            return exact

        matches = [
            name for name in domains
            if query in name.casefold() or name.casefold() in query
        ]
        if matches:
            return matches[0]

        best_match = max(domains, key=lambda name: SequenceMatcher(None, query, name.casefold()).ratio())
        if SequenceMatcher(None, query, best_match.casefold()).ratio() >= 0.40:
            return best_match
        return random.choice(domains)

    @classmethod
    def _synthesize_canonical_company(cls, candidate: Dict[str, Any]) -> Dict[str, Any]:
        """
        Balances the modelled statements of an advisory partnership from the data lake.
        Never used for a listed company or bank: those need real accounts.
        """
        company = dict(candidate)
        hist = dict(candidate["historicals"])
        years = list(candidate["years"])
        n_years = len(years)

        rev = list(hist["revenue"])
        cogs = list(hist.get("cogs", [round(r * 0.55, 2) for r in rev]))
        emp = list(hist.get("employee_costs", [round(r * 0.15, 2) for r in rev]))
        oth = list(hist.get("other_expenses", [round(r * 0.10, 2) for r in rev]))
        depr = list(hist.get("depreciation", [round(r * 0.04, 2) for r in rev]))
        interest = list(hist.get("interest", [round(r * 0.01, 2) for r in rev]))
        tax = list(hist.get("tax", [round(max(0.0, r - c - e - o - d - i) * 0.25, 2)
                                    for r, c, e, o, d, i in zip(rev, cogs, emp, oth, depr, interest)]))
        div = list(hist.get("dividends", [round(t * 0.35, 2) for t in tax]))
        net_inc = [round(r - c - e - o - d - i - t, 2)
                   for r, c, e, o, d, i, t in zip(rev, cogs, emp, oth, depr, interest, tax)]

        cash = list(hist["cash"])
        rec = list(hist["receivables"])
        inv = list(hist["inventory"])
        nfa = list(hist["net_fixed_assets"])
        pay = list(hist["payables"])
        debt = list(hist["debt"])
        sc = list(hist["share_capital"])
        re_arr = list(hist["retained_earnings"])

        total_assets = [round(c + r + iv + nf, 6) for c, r, iv, nf in zip(cash, rec, inv, nfa)]
        total_liab = [round(p + d, 6) for p, d in zip(pay, debt)]
        re_reconciled = [round(ta - (p + d + s), 6) for ta, p, d, s in zip(total_assets, pay, debt, sc)]

        capex = []
        for i in range(n_years):
            prev_nfa = nfa[i-1] if i > 0 else nfa[0] * 0.95
            delta_nfa = nfa[i] - prev_nfa
            c_val = max(0.0, round(delta_nfa + depr[i], 4))
            capex.append(c_val)

        ocf = []
        icf = []
        fcf = []
        for i in range(n_years):
            delta_ar = rec[i] - (rec[i-1] if i > 0 else rec[0] * 0.95)
            delta_inv = inv[i] - (inv[i-1] if i > 0 else inv[0] * 0.95)
            delta_ap = pay[i] - (pay[i-1] if i > 0 else pay[0] * 0.95)
            oc = round(net_inc[i] + depr[i] - delta_ar - delta_inv + delta_ap, 4)
            ic = round(-capex[i], 4)
            delta_debt = debt[i] - (debt[i-1] if i > 0 else debt[0])
            fc = round(delta_debt - div[i], 4)
            ocf.append(oc)
            icf.append(ic)
            fcf.append(fc)

        histories = {
            "revenue": rev,
            "cogs": cogs,
            "employee_costs": emp,
            "other_expenses": oth,
            "depreciation": depr,
            "interest": interest,
            "tax": tax,
            "dividends": div,
            "cash": cash,
            "receivables": rec,
            "inventory": inv,
            "net_fixed_assets": nfa,
            "other_assets": [0.0] * n_years,
            "payables": pay,
            "other_liabilities": [0.0] * n_years,
            "debt": debt,
            "share_capital": sc,
            "retained_earnings": re_reconciled,
            "reported_net_ppe": nfa,
            "reported_accounts_payable": pay,
            "total_assets": total_assets,
            "total_liabilities": total_liab,
            "total_equity": [round(s + r, 6) for s, r in zip(sc, re_reconciled)],
            "capex": capex,
            "operating_cash_flow": ocf,
            "investing_cash_flow": icf,
            "financing_cash_flow": fcf,
            "reported_net_income": net_inc,
        }

        shares = float(candidate["shares_outstanding"])
        price = float(candidate["current_market_price"])
        market_cap = round(price * shares, 2)

        company.update({
            "name": candidate["name"],
            "ticker": candidate["ticker"],
            "exchange": candidate["exchange"],
            "currency": candidate["currency"],
            "currency_unit": candidate["currency_unit"],
            "shares_unit": candidate["shares_unit"],
            "industry": candidate["industry"],
            "sector": candidate.get("industry", ""),
            "current_market_price": price,
            "shares_outstanding": shares,
            "market_cap": market_cap,
            "beta": float(candidate.get("beta", 1.0)),
            "years": years,
            "historicals": histories,
            "data_source": MODELLED_SOURCE,
        })
        return company

    @staticmethod
    def _extract_live_company(candidate: Dict[str, Any]) -> Dict[str, Any]:
        """Fetch current company metadata and annual statements from Yahoo Finance."""
        import yfinance as yf

        ticker_symbol = candidate["ticker"]
        stock = yf.Ticker(ticker_symbol)
        info = fetch_quote_info(stock, ticker_symbol)
        if info.get("statement_currency_missing"):
            raise ValueError("the currency of the annual statements is unavailable")
        income = stock.income_stmt
        balance = stock.balance_sheet
        cashflow = stock.cashflow
        if income.empty or balance.empty or cashflow.empty:
            raise ValueError("one or more annual financial statements are unavailable")

        def period_map(frame: pd.DataFrame) -> Dict[pd.Timestamp, Any]:
            periods = {}
            for column in frame.columns:
                date = pd.to_datetime(column, errors="coerce")
                if not pd.isna(date):
                    periods[pd.Timestamp(date).normalize()] = column
            return periods

        income_periods = period_map(income)
        balance_periods = period_map(balance)
        cashflow_periods = period_map(cashflow)
        common_periods = sorted(set(income_periods) & set(balance_periods) & set(cashflow_periods))
        periods = common_periods[-5:]
        if len(periods) < 4:
            raise ValueError(f"only {len(periods)} overlapping annual periods are available; at least 4 are required")

        if is_financial_company(income, balance, periods[-4:]):
            raise FinancialCompany(f"{ticker_symbol} reports its accounts as a bank, lender or insurer does")

        def row_value(
            frame: pd.DataFrame,
            column: Any,
            aliases: Tuple[str, ...],
            default: Optional[float] = 0.0,
        ) -> Optional[float]:
            labels = {re.sub(r"[^a-z0-9]", "", str(label).casefold()): label for label in frame.index}
            for alias in aliases:
                normalized = re.sub(r"[^a-z0-9]", "", alias.casefold())
                label = labels.get(normalized)
                if label is not None:
                    value = pd.to_numeric(frame.at[label, column], errors="coerce")
                    if pd.notna(value) and math.isfinite(float(value)):
                        return float(value)
            return default

        raw_trade_curr = str(info.get("currency") or ("INR" if ticker_symbol.endswith(".NS") else "USD")).strip()
        is_gbp_pence = raw_trade_curr in {"GBp", "GBX"}
        trade_currency = "GBP" if is_gbp_pence else raw_trade_curr.upper()
        fin_currency = str(info.get("financialCurrency") or trade_currency).strip().upper()
        if fin_currency in {"GBP_PENCE", "GBPENCE"}:
            fin_currency = "GBP"
        currency = fin_currency or trade_currency
        scale = 1e7 if currency == "INR" else 1e9
        histories: Dict[str, List[float]] = {
            key: [] for key in (
                "revenue", "cogs", "employee_costs", "other_expenses", "depreciation",
                "interest", "tax", "dividends", "cash", "receivables", "inventory",
                "net_fixed_assets", "payables", "debt", "share_capital",
                "retained_earnings", "reported_net_ppe", "reported_intangibles", "reported_accounts_payable",
                "total_assets", "total_liabilities", "total_equity", "capex",
                "operating_cash_flow", "investing_cash_flow", "financing_cash_flow",
                "reported_net_income",
            )
        }
        years = []
        without_spending = without_basics = None
        sales, sales_source = total_sales(income, periods[-4:])

        for period in periods:
            income_column = income_periods[period]
            balance_column = balance_periods[period]
            cashflow_column = cashflow_periods[period]
            revenue = sales.get(period)
            total_assets = row_value(balance, balance_column, ("Total Assets",), None)
            total_equity = row_value(
                balance, balance_column,
                ("Total Equity Gross Minority Interest", "Stockholders Equity", "Common Stock Equity"),
                None,
            )
            total_liabilities = row_value(
                balance, balance_column, ("Total Liabilities Net Minority Interest", "Total Liabilities"), None
            )
            if revenue is None or revenue <= 0 or total_assets is None or total_equity is None:
                without_basics = period.year
                continue
            spending = row_value(cashflow, cashflow_column, ("Capital Expenditure", "Capital Expenditures"), None)
            if spending is None:
                without_spending = period.year
                continue
            if total_liabilities is None:
                total_liabilities = total_assets - total_equity

            cogs = row_value(income, income_column, ("Cost Of Revenue", "Reconciled Cost Of Revenue"), 0.0) or 0.0
            # The income statement's own row leaves out depreciation counted in cost of sales, so it comes last.
            depreciation = row_value(income, income_column, ("Reconciled Depreciation",), None)
            if depreciation is None:
                depreciation = row_value(cashflow, cashflow_column, ("Depreciation And Amortization", "Depreciation"), None)
            if depreciation is None:
                depreciation = row_value(
                    income, income_column, ("Depreciation And Amortization In Income Statement", "Depreciation"), 0.0
                ) or 0.0
            interest = row_value(
                income, income_column, ("Interest Expense Non Operating", "Interest Expense"), 0.0
            ) or 0.0
            tax = row_value(income, income_column, ("Tax Provision", "Tax Effect Of Unusual Items"), 0.0) or 0.0
            net_income = row_value(
                income, income_column,
                ("Net Income Common Stockholders", "Net Income", "Net Income From Continuing Operation Net Minority Interest"),
                None,
            )
            if net_income is None:
                net_income = revenue - cogs - depreciation - interest - tax

            employee_costs = row_value(
                income, income_column,
                ("Employee Benefits Expense", "Salaries And Wages", "Personnel Expense"),
                0.0,
            ) or 0.0
            other_expenses = revenue - cogs - employee_costs - depreciation - interest - tax - net_income

            cash = row_value(
                balance, balance_column, ("Cash And Cash Equivalents", "Cash Cash Equivalents And Short Term Investments"),
                0.0,
            ) or 0.0
            receivables = row_value(
                balance, balance_column, ("Accounts Receivable", "Receivables"), 0.0
            ) or 0.0
            inventory = row_value(balance, balance_column, ("Inventory",), 0.0) or 0.0
            reported_ppe = row_value(balance, balance_column, ("Net PPE", "Net Property Plant Equipment"), 0.0) or 0.0
            intangibles = row_value(balance, balance_column, ("Other Intangible Assets",), None)
            if intangibles is None:
                # A combined total alone does not say how much is goodwill, so it stays with other assets.
                combined = row_value(balance, balance_column, ("Goodwill And Other Intangible Assets",), None)
                goodwill = row_value(balance, balance_column, ("Goodwill",), None)
                intangibles = max(0.0, combined - goodwill) if combined is not None and goodwill is not None else 0.0
            debt = row_value(balance, balance_column, ("Total Debt",), None)
            if debt is None:
                debt = (
                    (row_value(balance, balance_column, ("Long Term Debt", "Long Term Debt And Capital Lease Obligation"), 0.0) or 0.0)
                    + (row_value(balance, balance_column, ("Current Debt", "Current Debt And Capital Lease Obligation"), 0.0) or 0.0)
                )
            reported_payables = row_value(
                balance, balance_column, ("Accounts Payable", "Payables"), 0.0
            ) or 0.0
            share_capital = row_value(balance, balance_column, ("Common Stock", "Capital Stock"), 0.0) or 0.0
            retained_earnings = total_equity - share_capital
            dividends = abs(row_value(
                cashflow, cashflow_column, ("Cash Dividends Paid", "Common Stock Dividend Paid"), 0.0
            ) or 0.0)
            other_assets_and_ppe = total_assets - cash - receivables - inventory
            other_liabilities_and_payables = total_liabilities - debt
            if other_assets_and_ppe < 0 or other_liabilities_and_payables < 0:
                raise ValueError(f"reported balance-sheet components do not reconcile for FY{period.year}")

            values = {
                "revenue": revenue, "cogs": cogs, "employee_costs": employee_costs,
                "other_expenses": other_expenses, "depreciation": depreciation,
                "interest": interest, "tax": tax, "dividends": dividends,
                "cash": cash, "receivables": receivables, "inventory": inventory,
                "net_fixed_assets": other_assets_and_ppe, "payables": other_liabilities_and_payables,
                "debt": debt, "share_capital": share_capital, "retained_earnings": retained_earnings,
                "reported_net_ppe": reported_ppe, "reported_intangibles": intangibles,
                "reported_accounts_payable": reported_payables,
                "total_assets": total_assets, "total_liabilities": total_liabilities,
                "total_equity": total_equity, "capex": abs(spending),
                "operating_cash_flow": row_value(cashflow, cashflow_column, ("Operating Cash Flow",), 0.0) or 0.0,
                "investing_cash_flow": row_value(cashflow, cashflow_column, ("Investing Cash Flow",), 0.0) or 0.0,
                "financing_cash_flow": row_value(cashflow, cashflow_column, ("Financing Cash Flow",), 0.0) or 0.0,
                "reported_net_income": net_income,
            }
            for key, value in values.items():
                histories[key].append(round(float(value) / scale, 6))
            model_assets = round(total_assets / scale, 6)
            model_cash = histories["cash"][-1]
            model_receivables = histories["receivables"][-1]
            model_inventory = histories["inventory"][-1]
            model_payables = histories["payables"][-1]
            model_debt = histories["debt"][-1]
            model_share_capital = histories["share_capital"][-1]
            histories["net_fixed_assets"][-1] = model_assets - (
                (model_cash + model_receivables) + model_inventory
            )
            histories["retained_earnings"][-1] = model_assets - (
                (model_payables + model_debt) + model_share_capital
            )
            years.append(f"FY{period.year % 100:02d}A")

        # Only the oldest year listed may be left out: it is often incomplete.
        if without_basics and without_basics > periods[0].year:
            raise ValueError(f"sales, assets or equity are not reported for FY{without_basics}")
        if without_spending and (len(years) < 4 or without_spending > periods[0].year):
            raise SpendingNotReported(f"{ticker_symbol} reports no capital spending for FY{without_spending}")
        if len(years) < 4:
            raise ValueError(f"only {len(years)} complete income/balance/cash-flow periods could be mapped")

        current_price = info.get("currentPrice") or info.get("regularMarketPrice")
        shares_outstanding = info.get("sharesOutstanding")
        market_cap = info.get("marketCap")
        if not current_price or not shares_outstanding or not market_cap:
            raise ValueError("live quote, shares outstanding, or market capitalization is unavailable")

        current_price = float(current_price)
        market_cap = float(market_cap)
        if is_gbp_pence:
            current_price = current_price / 100.0

        # Align trading currency (e.g. USD ADR or GBP) with statement financialCurrency (e.g. TWD, DKK, EUR)
        if trade_currency != currency:
            from src.datalake.fx_service import get_fx_to_usd
            fx_trade = get_fx_to_usd(trade_currency)
            fx_fin = get_fx_to_usd(currency)
            if fx_trade > 0 and fx_fin > 0:
                conv = fx_trade / fx_fin
                current_price = current_price * conv
                market_cap = market_cap * conv

        ticker_exchange = "NSE" if ticker_symbol.endswith(".NS") else str(info.get("exchange") or "NASDAQ")
        found_beta = market_beta.measure_beta(ticker_symbol, stock) or market_beta.reported_beta(ticker_symbol, info.get("beta"))
        beta = found_beta or market_beta.assumed_beta(candidate.get("beta", 1.0))
        company = dict(candidate)
        company.update({
            "name": info.get("longName") or info.get("shortName") or candidate["name"],
            "ticker": ticker_symbol,
            "exchange": ticker_exchange,
            "currency": currency,
            "currency_unit": f"{currency} {'crore' if currency == 'INR' else 'billion'}",
            "shares_unit": "crore" if currency == "INR" else "billion",
            "industry": info.get("industry") or info.get("sector") or candidate["industry"],
            "sector": info.get("sector") or candidate.get("industry", ""),
            "current_market_price": float(current_price),
            "shares_outstanding": float(shares_outstanding) / scale,
            "market_cap": float(market_cap) / scale,
            "beta": beta.value,
            "beta_source": beta.source,
            "beta_is_assumed": found_beta is None,
            "years": years,
            "historicals": split_filing(histories),
            "sales_source": sales_source,
            "data_source": "Yahoo Finance annual statements and current quote",
        })
        return company

    def _build_engine_config(self, c: Dict[str, Any]) -> Dict[str, Any]:
        """Calibrates historical statements into financial_engine schema."""
        if c.get("model_archetype") == "bank_fi":
            from financial_engine.valuation.bank_model import build_bank_config

            return build_bank_config(c, *self._capm_defaults(str(c["currency"]).upper()))
        hist = c["historicals"]
        n_hist = len(c["years"])

        # Calculate historical revenue growth & project next 5 years
        revs = hist["revenue"]
        growth_rates = [
            (revs[i] - revs[i-1]) / revs[i-1]
            for i in range(1, n_hist) if revs[i-1] > 0
        ]
        if not growth_rates:
            raise ValueError("At least two positive-revenue periods are required to calibrate growth.")
        avg_growth = max(0.04, min(0.35, sum(growth_rates) / len(growth_rates)))
        # Taper growth gradually into steady state
        proj_growth = [
            round(avg_growth * 0.95, 4),
            round(avg_growth * 0.88, 4),
            round(avg_growth * 0.80, 4),
            round(avg_growth * 0.72, 4),
            round(avg_growth * 0.65, 4),
        ]

        # Calculate margin ratios
        avg_emp = sum(hist["employee_costs"]) / sum(revs)
        avg_oth = sum(hist["other_expenses"]) / sum(revs)

        # Days metrics anchored on the latest actual year: a generic cap (e.g. 120 days) would force
        # an artificial one-year swing in working capital and distort year-1 free cash flow.
        avg_ar_days = latest_days(hist["receivables"], revs)
        avg_inv_days = latest_days(hist["inventory"], hist["cogs"])
        avg_ap_days = latest_days(hist["payables"], hist["cogs"])

        # Prepayments, accruals and tax due rise with sales. An insurer's are reserves held against
        # claims, not cash its owners can take out, so those stay at their latest balance.
        owed_follows_sales = "insurance" not in str(c["industry"]).lower()

        # The company's own share of sales, however high or low: chip makers spend 40% and software firms 1%.
        capex_pct = sum(hist["capex"]) / sum(revs)
        depr_pct, unexplained = yearly_wear(hist["depreciation"], hist["net_fixed_assets"])
        # Depreciation of assets the accounts do not show is still a cost.
        avg_oth += unexplained / sum(revs[1:])

        # Tax rate
        tax_rate = max(0.18, min(0.30, hist["tax"][-1] / max(1.0, (hist["revenue"][-1] - hist["cogs"][-1] - hist["employee_costs"][-1] - hist["other_expenses"][-1] - hist["depreciation"][-1] - hist["interest"][-1]))))

        # Debt repayment
        repay_val = hist["debt"][-1] / 5.0
        interest_rate = hist["interest"][-1] / max(1.0, hist["debt"][-1])
        interest_rate = max(0.02, min(0.20, interest_rate))
        mcap_ref = float(c.get("market_cap") or (c.get("current_market_price", 0.0) * c.get("shares_outstanding", 1.0)) or sum(revs) or 100.0)
        debt_weight = hist["debt"][-1] / max(1.0, hist["debt"][-1] + mcap_ref)
        debt_weight = max(0.01, min(0.35, debt_weight))
        is_usd = str(c.get("currency", "USD")).upper() == "USD"

        curr_code = str(c.get("currency", "USD")).upper()
        def_rf, def_erp, def_tgr = self._capm_defaults(curr_code)
        return {
            "metadata": {
                "name": c["name"],
                "ticker": c["ticker"].replace(".NS", ""),
                "industry": c["industry"],
                "currency": c["currency"],
                "currency_unit": c["currency_unit"],
                "shares_unit": c["shares_unit"],
                "historical_years": c["years"],
                "projection_years": ["FY26E", "FY27E", "FY28E", "FY29E", "FY30E"],
                "description": (
                    f"{c.get('data_source') or 'Financial statements and quote'} for {c['name']} ({c['exchange']})"
                    + (f" [{c['data_tier']}]" if c.get("data_tier") else "")
                    + "; goodwill, investments and other assets stay at their latest balance, and amounts owed other than"
                      " supplier bills and debt " + ("grow with revenue." if owed_follows_sales else "are held at their latest balance.")
                )
            },
            "historicals": hist,
            "assumptions": {
                "revenue_growth": proj_growth,
                "cogs_pct_revenue": None,
                "employee_pct_revenue": [round(avg_emp, 4)] * 5,
                "other_opex_pct_revenue": [round(avg_oth, 4)] * 5,
                "receivable_days": [round(avg_ar_days, 1)] * 5,
                "inventory_days": [round(avg_inv_days, 1)] * 5,
                "payable_days": [round(avg_ap_days, 1)] * 5,
                "other_liabilities_follow_revenue": owed_follows_sales,
                "capex_pct_revenue": [round(capex_pct, 4)] * 5,
                "depreciation_pct_opening_nb": [round(depr_pct, 4)] * 5,
                "interest_rate": [round(interest_rate, 4)] * 5,
                "debt_repayment": [repay_val] * 5,
                "tax_rate": [round(tax_rate, 4)] * 5,
                "dividend_payout": [0.25] * 5
            },
            "valuation_inputs": {
                "risk_free_rate": c.get("risk_free_rate", def_rf),
                "beta": c.get("beta", 1.0),
                "equity_risk_premium": c.get("equity_risk_premium", def_erp),
                "pretax_cost_of_debt": round(def_rf + 0.022, 4),
                "debt_weight": debt_weight,
                "terminal_growth_rate": c.get("terminal_growth_rate", def_tgr),
                "shares_outstanding": c.get("shares_outstanding", 1.0),
                "exit_multiple_ev_ebitda": c.get("exit_multiple_ev_ebitda", 14.0),
                "current_market_price": c.get("current_market_price", 0.0)
            }
        }

    def _export_excel_workbook(self, c: Dict[str, Any], file_path: str) -> None:
        """Constructs an institutional 4-tab Excel workbook of the live scraped financials."""
        wb = openpyxl.Workbook()
        # Remove default sheet
        wb.remove(wb.active)

        navy_fill = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
        header_fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
        white_bold = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
        regular_font = Font(name="Calibri", size=11)
        bold_font = Font(name="Calibri", size=11, bold=True)
        thin_border = Border(
            left=Side(style='thin', color='CBD5E1'),
            right=Side(style='thin', color='CBD5E1'),
            top=Side(style='thin', color='CBD5E1'),
            bottom=Side(style='thin', color='CBD5E1')
        )

        hist = c["historicals"]
        years = c["years"]
        owed_and_equity = [
            sum(line) for line in zip(*(hist[k] for k in (
                "payables", "other_liabilities", "debt", "share_capital", "retained_earnings"
            )))
        ]

        # Sheet 1: Income Statement
        ws_is = wb.create_sheet(title="Income Statement")
        is_rows = [
            ("Line Item", *years),
            ("Revenue", *hist["revenue"]),
            ("Cost of Goods Sold (COGS)", *hist["cogs"]),
            ("Gross Profit", *[hist["revenue"][i] - hist["cogs"][i] for i in range(len(years))]),
            ("Employee Benefit Expenses", *hist["employee_costs"]),
            ("Other Operating Expenses (reconciled)", *hist["other_expenses"]),
            ("EBITDA", *[
                hist["revenue"][i] - hist["cogs"][i] - hist["employee_costs"][i] - hist["other_expenses"][i]
                for i in range(len(years))
            ]),
            ("Depreciation & Amortization", *hist["depreciation"]),
            ("Operating Profit (EBIT)", *[
                hist["revenue"][i] - hist["cogs"][i] - hist["employee_costs"][i]
                - hist["other_expenses"][i] - hist["depreciation"][i]
                for i in range(len(years))
            ]),
            ("Finance / Interest Costs", *hist["interest"]),
            ("Income Tax Expense", *hist["tax"]),
            ("Profit Before Tax (PBT)", *[
                hist["revenue"][i] - hist["cogs"][i] - hist["employee_costs"][i]
                - hist["other_expenses"][i] - hist["depreciation"][i] - hist["interest"][i]
                for i in range(len(years))
            ]),
            ("Reported Net Income", *hist["reported_net_income"]),
            ("Net Profit After Tax (reconciled)", *[
                hist["revenue"][i] - hist["cogs"][i] - hist["employee_costs"][i]
                - hist["other_expenses"][i] - hist["depreciation"][i] - hist["interest"][i] - hist["tax"][i]
                for i in range(len(years))
            ]),
        ]
        is_rows.extend([
            ("BALANCE SHEET", *[""] * len(years)),
            ("Cash & Cash Equivalents", *hist["cash"]),
            ("Accounts Receivable", *hist["receivables"]),
            ("Inventory", *hist["inventory"]),
            ("Net PPE (reported)", *hist["reported_net_ppe"]),
            ("Net Fixed Assets (PP&E and Intangibles)", *hist["net_fixed_assets"]),
            ("Goodwill, Investments & Other Assets", *hist["other_assets"]),
            ("Total Assets", *hist["total_assets"]),
            ("Accounts Payable", *hist["payables"]),
            ("Other Liabilities (excluding debt)", *hist["other_liabilities"]),
            ("Total Debt", *hist["debt"]),
            ("Share Capital", *hist["share_capital"]),
            ("Other Equity incl. Retained Earnings (engine aggregation)", *hist["retained_earnings"]),
            ("TOTAL LIABILITIES & EQUITY", *owed_and_equity),
            ("Reported Liabilities", *hist["total_liabilities"]),
            ("Reported Total Equity", *hist["total_equity"]),
            ("CASH FLOW STATEMENT", *[""] * len(years)),
            ("Net Cash from Operating Activities", *hist["operating_cash_flow"]),
            ("Net Cash from Investing Activities", *hist["investing_cash_flow"]),
            ("Net Cash from Financing Activities", *hist["financing_cash_flow"]),
            ("Capital Expenditures", *[-amount for amount in hist["capex"]]),
            ("Dividends Paid", *[-amount for amount in hist["dividends"]]),
            ("Closing Cash Balance", *hist["cash"]),
        ])
        self._populate_sheet(
            ws_is, is_rows, f"{c['name']} — Income Statement ({c['currency_unit']})",
            navy_fill, header_fill, white_bold, regular_font, bold_font, thin_border,
        )

        # Sheet 2: Balance Sheet
        ws_bs = wb.create_sheet(title="Balance Sheet")
        bs_rows = [
            ("Line Item", *years),
            ("Cash & Equivalents", *hist["cash"]),
            ("Trade Receivables (AR)", *hist["receivables"]),
            ("Inventories", *hist["inventory"]),
            ("Net PP&E (reported)", *hist["reported_net_ppe"]),
            ("Net Fixed Assets (PP&E and Intangibles)", *hist["net_fixed_assets"]),
            ("Goodwill, Investments & Other Assets", *hist["other_assets"]),
            ("TOTAL ASSETS", *[sum(line) for line in zip(*(hist[k] for k in (
                "cash", "receivables", "inventory", "net_fixed_assets", "other_assets"
            )))]),
            ("Accounts Payable", *hist["payables"]),
            ("Other Liabilities (excluding debt)", *hist["other_liabilities"]),
            ("Total Borrowings & Debt", *hist["debt"]),
            ("Share Capital", *hist["share_capital"]),
            ("Other Equity incl. Retained Earnings (engine aggregation)", *hist["retained_earnings"]),
            ("Reported Total Liabilities", *hist["total_liabilities"]),
            ("Reported Total Equity", *hist["total_equity"]),
            ("TOTAL LIABILITIES & EQUITY", *owed_and_equity),
            ("Balance Verification Check (Assets - L&E)", *[
                round(assets - total, 6) for assets, total in zip(hist["total_assets"], owed_and_equity)
            ]),
        ]
        self._populate_sheet(
            ws_bs, bs_rows, f"{c['name']} — Balance Sheet ({c['currency_unit']})",
            navy_fill, header_fill, white_bold, regular_font, bold_font, thin_border,
        )

        # Sheet 3: Cash Flow Statement
        ws_cf = wb.create_sheet(title="Cash Flow")
        cf_rows = [
            ("Line Item", *years),
            ("Net Cash from Operating Activities", *hist["operating_cash_flow"]),
            ("Net Cash from Investing Activities", *hist["investing_cash_flow"]),
            ("Net Cash from Financing Activities", *hist["financing_cash_flow"]),
            ("Capital Expenditures", *[-amount for amount in hist["capex"]]),
            ("Dividends Paid", *[-amount for amount in hist["dividends"]]),
            ("Depreciation & Amortization", *hist["depreciation"]),
            ("Closing Cash Balance", *hist["cash"]),
        ]
        self._populate_sheet(
            ws_cf, cf_rows, f"{c['name']} — Cash Flow Statement ({c['currency_unit']})",
            navy_fill, header_fill, white_bold, regular_font, bold_font, thin_border,
        )

        # Sheet 4: Company Metadata
        ws_meta = wb.create_sheet(title="Metadata")
        meta_rows = [
            ("Property", "Value"),
            ("Company Name", c["name"]),
            ("Ticker", c["ticker"]),
            ("Exchange", c["exchange"]),
            ("Sector", c.get("sector", c["industry"])),
            ("Industry", c["industry"]),
            ("Currency", c["currency"]),
            ("Currency Unit", c["currency_unit"]),
            ("Current Market Price", c["current_market_price"]),
            ("Shares Outstanding", c["shares_outstanding"]),
            ("Market Capitalization", c["market_cap"]),
            ("Market Beta", c["beta"]),
            ("Data Source", c["data_source"]),
            ("Statement Mapping", "Other assets and non-debt liabilities are aggregated to balance the engine schema."),
            ("Extraction Mode", "Live annual statement and quote retrieval"),
        ]
        self._populate_sheet(ws_meta, meta_rows, c["name"] + " — Market Metadata", navy_fill, header_fill, white_bold, regular_font, bold_font, thin_border)

        wb.save(file_path)

    def _populate_sheet(self, ws, rows, title, navy_fill, header_fill, white_bold, regular_font, bold_font, thin_border):
        ws.append([title])
        ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(rows[0]))
        ws.cell(row=1, column=1).fill = navy_fill
        ws.cell(row=1, column=1).font = white_bold
        ws.cell(row=1, column=1).alignment = Alignment(horizontal="center", vertical="center")

        ws.append([]) # spacer

        for r_idx, row in enumerate(rows, start=3):
            ws.append(row)
            is_header = (r_idx == 3)
            is_total = ("TOTAL" in str(row[0]).upper() or "GROSS PROFIT" in str(row[0]).upper() or "EBIT" in str(row[0]).upper() or "NET PROFIT" in str(row[0]).upper())
            for c_idx in range(1, len(row) + 1):
                cell = ws.cell(row=r_idx, column=c_idx)
                cell.border = thin_border
                if is_header:
                    cell.fill = header_fill
                    cell.font = white_bold
                    cell.alignment = Alignment(horizontal="center")
                elif is_total:
                    cell.font = bold_font
                    if c_idx > 1 and isinstance(cell.value, (int, float)):
                        cell.number_format = "#,##0.0"
                else:
                    cell.font = regular_font
                    if c_idx > 1 and isinstance(cell.value, (int, float)):
                        cell.number_format = "#,##0.0"

        # Auto-adjust column widths
        for col in ws.columns:
            max_len = max(len(str(cell.value or '')) for cell in col)
            col_letter = get_column_letter(col[0].column)
            ws.column_dimensions[col_letter].width = max(max_len + 3, 14)
