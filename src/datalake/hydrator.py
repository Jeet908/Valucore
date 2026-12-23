"""
src/datalake/hydrator.py — On-Demand 3-Tier Entity Hydrator for the Institutional Data Lake.
Resolves any UniverseEntity (Corporate, Global Bank, or Big-4 Private Partnership) into
canonical normalized financials ready for FinancialEngine & ExecutivePackCompiler.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.datalake.catalog_store import PROJECT_ROOT, institutional_catalog
from src.datalake.parquet_io import write_snapshot_parquet
from src.datalake.schemas import HydrationResult, ModelArchetype, UniverseEntity

logger = logging.getLogger(__name__)

ASSUMED_BANK_BETA = 1.05

LAKE_SNAPSHOTS_DIR = PROJECT_ROOT / "data" / "lake" / "snapshots"


class EntityHydrator:
    """Hydrates Corporate, Global Bank (`bank_fi`), and Big-4 Advisory (`advisory_partnership`) entities."""

    def hydrate(
        self,
        entity_or_id: str | UniverseEntity,
        force_refresh: bool = False,
        cache_dir: Path | None = None,
    ) -> HydrationResult:
        """Hydrate an entity. `cache_dir` is the caller's cache of real filings for listed corporates."""
        from src.ingestion.live_web_scraper import MODELLED_SOURCE

        if isinstance(entity_or_id, UniverseEntity):
            entity = entity_or_id
        else:
            found = institutional_catalog.get(entity_or_id)
            if found is None:
                raise ValueError(f"Entity '{entity_or_id}' not found in Institutional Data Lake.")
            entity = found

        if entity.model_archetype == ModelArchetype.ADVISORY_PARTNERSHIP:
            company_data = self._build_advisory_company_data(entity)
            tier = "Tier 2 (Authoritative Private Partnership Benchmark)"
            source_system = entity.data_source
        elif entity.model_archetype == ModelArchetype.BANK_FI:
            company_data, tier, source_system = self._hydrate_bank(entity, force_refresh=force_refresh)
        else:
            company_data, tier, source_system = self._hydrate_corporate(
                entity, force_refresh=force_refresh, cache_dir=cache_dir
            )

        if entity.model_archetype == ModelArchetype.ADVISORY_PARTNERSHIP:
            # These statements are built from headline ratios, whatever the headline source.
            company_data = {**company_data, "data_source": f"{MODELLED_SOURCE}. Headline source: {source_system}"}

        raw_bytes = json.dumps(company_data, sort_keys=True, default=str).encode("utf-8")
        sha256 = hashlib.sha256(raw_bytes).hexdigest()

        try:
            write_snapshot_parquet(
                entity_id=entity.entity_id,
                model_archetype=entity.model_archetype.value,
                region=entity.region,
                payload=company_data,
                base_dir=LAKE_SNAPSHOTS_DIR,
            )
        except Exception as exc:
            logger.debug("Non-fatal lake snapshot write note for %s: %s", entity.entity_id, exc)

        return HydrationResult(
            entity_id=entity.entity_id,
            model_archetype=entity.model_archetype,
            data_tier=tier,
            source_system=source_system,
            source_sha256=sha256,
            hydrated_at=datetime.now(timezone.utc),
            company_data=company_data,
        )

    def _build_advisory_company_data(self, entity: UniverseEntity) -> Dict[str, Any]:
        """Builds zero-inventory, EV-only 3-statement benchmark payload for Big-4 partnerships."""
        prof = entity.advisory_profile or {}
        hist_revs = list(prof.get("historical_revenues_usd_b") or [])
        base_rev = float(entity.annual_revenue_usd or (hist_revs[-1] if hist_revs else 45.0))
        if len(hist_revs) < 3:
            g = float(prof.get("revenue_growth", 0.05))
            hist_revs = [round(base_rev / ((1 + g) ** 2), 2), round(base_rev / (1 + g), 2), round(base_rev, 2)]

        ebit_m = float(prof.get("ebit_margin", 0.168))
        dso_days = float(prof.get("dso_days", 78.0))
        fy_end = int(prof.get("fiscal_year_end_month", 6))

        # Direct engagement delivery costs (consulting/audit staff billable hours); zero physical inventory
        cogs = [round(r * 0.38, 2) for r in hist_revs]
        employee_costs = [round(r * 0.28, 2) for r in hist_revs]
        other_expenses = [round(r * (1.0 - 0.38 - 0.28 - ebit_m - 0.025), 2) for r in hist_revs]
        depreciation = [round(r * 0.025, 2) for r in hist_revs]
        ebit = [round(r * ebit_m, 2) for r in hist_revs]
        interest = [round(r * 0.008, 2) for r in hist_revs]
        pbt = [round(e - i, 2) for e, i in zip(ebit, interest)]
        tax = [round(max(0.0, p * 0.22), 2) for p in pbt]
        pat = [round(p - t, 2) for p, t in zip(pbt, tax)]
        dividends = [round(max(0.0, p * 0.72), 2) for p in pat]  # Partner distributions

        cash = [round(r * 0.10, 2) for r in hist_revs]
        receivables = [round(r * dso_days / 365.0, 2) for r in hist_revs]
        inventory = [0.0, 0.0, 0.0]  # Zero physical inventory in advisory partnerships
        nfa = [round(r * 0.17, 2) for r in hist_revs]
        other_assets = [0.0, 0.0, 0.0]
        payables = [round(r * 0.08, 2) for r in hist_revs]
        debt = [round(r * 0.11, 2) for r in hist_revs]
        other_liab = [0.0, 0.0, 0.0]
        share_capital = [round(r * 0.06, 2) for r in hist_revs]
        retained_earnings = []
        for c, ar, nf, ap, d, sc in zip(cash, receivables, nfa, payables, debt, share_capital):
            ta = c + ar + nf
            retained_earnings.append(round(ta - (ap + d + sc), 2))

        capex = [round(r * 0.028, 2) for r in hist_revs]

        return {
            "entity_id": entity.entity_id,
            "name": entity.name,
            "ticker": None,
            "is_public": False,
            "entity_type": entity.entity_type.value,
            "model_archetype": ModelArchetype.ADVISORY_PARTNERSHIP.value,
            "valuation_basis": "enterprise_value_only",
            "benchmark_only_notice": entity.benchmark_only_notice,
            "currency": "USD",
            "currency_unit": "USD Billions",
            "shares_unit": "Private Partnership (No Shares)",
            "standard": "PRIVATE_LLP",
            "fy_end_month": fy_end,
            "sector": entity.gics_sector,
            "sub_industry": entity.sub_industry,
            "years": ["FY23A", "FY24A", "FY25A"],
            "revenue": hist_revs,
            "cogs": cogs,
            "employee_costs": employee_costs,
            "other_expenses": other_expenses,
            "depreciation": depreciation,
            "interest": interest,
            "tax": tax,
            "dividends": dividends,
            "cash": cash,
            "receivables": receivables,
            "inventory": inventory,
            "net_fixed_assets": nfa,
            "other_assets": other_assets,
            "payables": payables,
            "debt": debt,
            "other_liabilities": other_liab,
            "share_capital": share_capital,
            "retained_earnings": retained_earnings,
            "capex": capex,
            "shares_outstanding": None,
            "current_market_price": None,
            "beta": 0.92,
            "peer_tickers": entity.peer_tickers,
            "advisory_metrics": {
                "headcount": prof.get("headcount"),
                "partner_count": prof.get("partner_count"),
                "service_lines_usd_b": prof.get("service_lines_usd_b", {}),
                "revenue_per_employee_usd_k": round((base_rev * 1e6) / max(1, int(prof.get("headcount", 1))), 1),
                "wip_ar_lockup_days": dso_days,
            },
            "data_source": entity.data_source,
        }

    @staticmethod
    def _fetch_quote_info(ticker: str) -> Dict[str, Any]:
        import yfinance as yf

        from src.ingestion.yahoo_quote import fetch_quote_info

        return fetch_quote_info(yf.Ticker(ticker), ticker)

    @staticmethod
    def _fetch_bank_accounts(ticker: str, scale: float) -> Dict[str, Any]:
        import yfinance as yf

        from src.ingestion.bank_accounts import read_bank_accounts

        return read_bank_accounts(yf.Ticker(ticker), scale)

    def _bank_quote(self, entity: UniverseEntity) -> tuple[float, float]:
        """Real (price, shares) in the bank's currency and units.

        Raises LiveDataUnavailable without both: a made-up price would be shown to the
        reader as the market price and set the reported upside or downside.
        """
        from src.datalake.fx_service import get_fx_to_usd
        from src.ingestion.live_web_scraper import LiveDataUnavailable

        unavailable = f"No live share price and share count are available for {entity.entity_id}."
        if not entity.ticker:
            raise LiveDataUnavailable(unavailable)
        try:
            info = self._fetch_quote_info(entity.ticker)
            price = float(info.get("currentPrice") or info.get("regularMarketPrice") or 0.0)
            shares = float(info.get("sharesOutstanding") or 0.0)
        except Exception as exc:
            logger.warning("Quote fetch failed for %s: %s", entity.entity_id, exc)
            raise LiveDataUnavailable(unavailable) from exc
        if not (math.isfinite(price) and math.isfinite(shares) and price > 0 and shares > 0):
            raise LiveDataUnavailable(unavailable)
        accounts_in = str(info.get("financialCurrency") or entity.currency).strip().upper()
        if info.get("statement_currency_missing") or accounts_in != entity.currency:
            raise LiveDataUnavailable(f"The currency of {entity.entity_id}'s accounts could not be confirmed.")

        quoted_in = str(info.get("currency") or entity.currency).strip()
        if quoted_in in {"GBp", "GBX"}:
            price, quoted_in = price / 100.0, "GBP"
        if quoted_in.upper() != entity.currency:
            price *= get_fx_to_usd(quoted_in) / get_fx_to_usd(entity.currency)
        return round(price, 4), round(shares / self._bank_scale(entity), 6)

    @staticmethod
    def _bank_scale(entity: UniverseEntity) -> float:
        return 1e7 if entity.currency == "INR" else 1e9

    def _hydrate_bank(self, entity: UniverseEntity, force_refresh: bool = False) -> tuple[Dict[str, Any], str, str]:
        """A listed bank from its reported accounts; raises LiveDataUnavailable without them or a real quote."""
        from src.ingestion import market_beta
        from src.ingestion.live_web_scraper import LiveDataUnavailable

        price, shares = self._bank_quote(entity)
        try:
            accounts = self._fetch_bank_accounts(entity.ticker, self._bank_scale(entity))
        except Exception as exc:
            logger.warning("Bank accounts unavailable for %s: %s", entity.entity_id, exc)
            raise LiveDataUnavailable(f"No reported accounts are available for {entity.entity_id}.") from exc

        beta = market_beta.measure_beta(entity.ticker) or market_beta.assumed_beta(ASSUMED_BANK_BETA)
        source_label = f"Yahoo Finance annual accounts to {accounts['year_end']} and current quote. {beta.source}"
        if not accounts["dividends_reported"]:
            source_label += ". Dividends are not reported by the source, so growth is taken from reported equity alone"
        if not accounts["total_income_reported"]:
            source_label += ". Total income is not given by the source, so operating revenue is shown; the value uses neither"
        tier_label = "Tier 1: reported bank accounts"
        crore = entity.currency == "INR"
        prof = entity.bank_profile or {}

        payload = {
            "entity_id": entity.entity_id,
            "name": entity.name,
            "ticker": entity.ticker,
            "exchange": entity.exchange or "Listed",
            "is_public": True,
            "entity_type": entity.entity_type.value,
            "model_archetype": ModelArchetype.BANK_FI.value,
            "valuation_basis": "excess_return_and_pb",
            "currency": entity.currency,
            "currency_unit": "INR Crores" if crore else f"{entity.currency} Billions",
            "shares_unit": "Crores" if crore else "Billions",
            "standard": entity.accounting_standard,
            "fy_end_month": int(accounts["year_end"][5:7]),
            "sector": entity.gics_sector,
            "industry": f"{entity.gics_sector} - {entity.sub_industry}".strip(" -"),
            "sub_industry": entity.sub_industry,
            "years": accounts["years"],
            "historicals": self._bank_histories(accounts),
            "shares_outstanding": shares,
            "current_market_price": price,
            "market_cap": round(price * shares, 4),
            "beta": beta.value,
            "peer_tickers": entity.peer_tickers,
            "bank_metrics": {
                "year_end": accounts["year_end"],
                "total_assets": accounts["total_assets"],
                "tangible_equity": accounts["tangible_equity"],
                "dividends_reported": accounts["dividends_reported"],
                "regulatory_regime": entity.regulatory_regime,
                "gsib_bucket": entity.gsib_bucket,
                # Catalog figures for reference; the valuation does not use them.
                "catalog_cet1_pct": prof.get("cet1_pct"),
                "catalog_nim_pct": prof.get("nim_pct"),
            },
            "data_source": source_label,
        }
        return payload, tier_label, source_label

    @staticmethod
    def _bank_histories(accounts: Dict[str, Any]) -> Dict[str, List[float]]:
        """The accounts in the engine's statement layout, with assets net of deposits and other liabilities.

        Everything between income and pre-tax profit (staff, credit losses, minority interests)
        is one line, so profit equals what the bank reported for ordinary shareholders.
        """
        profit, tax, equity = accounts["profit"], accounts["tax"], accounts["equity"]
        zeros = [0.0] * len(equity)
        growth = [0.0] + [b - a for a, b in zip(equity, equity[1:])]
        zero_lines = (
            "cogs", "employee_costs", "depreciation", "interest", "cash", "receivables", "inventory",
            "other_assets", "payables", "other_liabilities", "debt", "share_capital", "reported_net_ppe", "reported_accounts_payable",
            "total_liabilities",
        )
        return {
            **{line: list(zeros) for line in zero_lines},
            "revenue": accounts["revenue"],
            "other_expenses": [r - t - p for r, t, p in zip(accounts["revenue"], tax, profit)],
            "tax": tax,
            "dividends": accounts["dividends"],
            "reported_net_income": profit,
            "net_fixed_assets": equity,
            "retained_earnings": equity,
            "total_assets": equity,
            "total_equity": equity,
            "capex": growth,
            "operating_cash_flow": profit,
            "investing_cash_flow": [-g for g in growth],
            "financing_cash_flow": [g - p for g, p in zip(growth, profit)],
        }

    def _hydrate_corporate(
        self, entity: UniverseEntity, force_refresh: bool = False, cache_dir: Path | None = None
    ) -> tuple[Dict[str, Any], str, str]:
        """Hydrates a listed corporate from real filings; raises LiveDataUnavailable without them."""
        from src.ingestion.live_web_scraper import LiveWebScraper

        company_data, _, _ = LiveWebScraper(cache_dir=cache_dir).discover_and_extract(
            domain=entity.gics_sector,
            ticker=entity.ticker,
            _skip_datalake=True,
        )
        company_data = {
            **company_data,
            "entity_id": entity.entity_id,
            "model_archetype": ModelArchetype.CORPORATE.value,
            "entity_type": entity.entity_type.value,
            "is_public": True,
        }
        return company_data, "Tier 1 (Live Filings / Cached)", str(company_data.get("data_source", "LiveWebScraper"))


entity_hydrator = EntityHydrator()
