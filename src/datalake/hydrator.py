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

        if entity.model_archetype in {ModelArchetype.ADVISORY_PARTNERSHIP, ModelArchetype.BANK_FI}:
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

    def _bank_quote(self, entity: UniverseEntity, fx: float) -> tuple[float, float]:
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

        quoted_in = str(info.get("currency") or entity.currency).strip()
        if quoted_in in {"GBp", "GBX"}:
            price, quoted_in = price / 100.0, "GBP"
        if quoted_in.upper() != entity.currency:
            price *= get_fx_to_usd(quoted_in) / fx
        scale = 1e7 if entity.currency == "INR" else 1e9
        return round(price, 2), round(shares / scale, 4)

    def _hydrate_bank(self, entity: UniverseEntity, force_refresh: bool = False) -> tuple[Dict[str, Any], str, str]:
        """Hydrates a Global Bank into balanced, ROE-calibrated statements; raises LiveDataUnavailable without a real quote."""
        prof = entity.bank_profile or {}
        rev = float(entity.annual_revenue_usd or 35.0)
        from src.datalake.fx_service import get_fx_to_usd

        fx = get_fx_to_usd(entity.currency)
        local_rev = rev / fx if fx > 0 else rev
        if entity.currency == "INR":
            local_rev = local_rev * 100.0
            unit_label = "INR Crores"
        else:
            unit_label = f"{entity.currency} Billions"

        nim_pct = float(prof.get("nim_pct", 2.5))
        eff_ratio = float(prof.get("efficiency_ratio_pct", 55.0)) / 100.0
        cet1_pct = float(prof.get("cet1_pct", 13.5))
        credit_bps = float(prof.get("credit_cost_bps", 40.0))
        ldr_pct = float(prof.get("ldr_pct", 80.0))
        roe_pct = max(6.0, float(prof.get("roe_pct", 13.5)))

        # Gross banking income = Interest Income + Non-Interest Income; Cost of Funds (cogs) ~ 44%
        # Net Operating Income (Gross Profit) = NII + Fees (~56% of gross income)
        hist_revs = [round(local_rev * 0.88, 2), round(local_rev * 0.94, 2), round(local_rev, 2)]
        cost_of_funds_pct = 0.44
        cogs = [round(r * cost_of_funds_pct, 2) for r in hist_revs]
        net_op_inc = [r - c for r, c in zip(hist_revs, cogs)]
        employee_costs = [round(noi * eff_ratio * 0.58, 2) for noi in net_op_inc]
        other_expenses = [round(noi * eff_ratio * 0.42, 2) for noi in net_op_inc]
        depreciation = [round(noi * 0.04, 2) for noi in net_op_inc]
        interest = [round(noi * 0.02, 2) for noi in net_op_inc]  # Parent / wholesale debt interest
        pbt = [noi - e - o - d - it for noi, e, o, d, it in zip(net_op_inc, employee_costs, other_expenses, depreciation, interest)]
        tax = [round(max(0.0, p * 0.22), 2) for p in pbt]
        pat = [round(p - t, 2) for p, t in zip(pbt, tax)]
        dividends = [round(max(0.0, p * 0.35), 2) for p in pat]

        # Capitalized Book Equity calibrated from ROE (Assets = Cash + Op AR + Earning/Fixed Assets)
        equity = [round(max(p / (roe_pct / 100.0), r * 0.85), 2) for p, r in zip(pat, hist_revs)]
        cash = [round(eq * 0.45, 2) for eq in equity]
        receivables = [round(r * 0.06, 2) for r in hist_revs]  # Fee & clearing receivables
        inventory = [0.0, 0.0, 0.0]
        payables = [round(r * 0.05, 2) for r in hist_revs]     # Operational clearing payables
        # Non-deposit parent/senior debt (~25% of equity) so DCF Equity Bridge reflects true bank equity
        debt = [round(eq * 0.25, 2) for eq in equity]
        share_capital = [round(eq * 0.25, 2) for eq in equity]
        retained_earnings = [round(eq * 0.75, 2) for eq in equity]
        nfa = [round((eq + p + d) - (c + ar), 2) for eq, p, d, c, ar in zip(equity, payables, debt, cash, receivables)]
        other_assets = [0.0, 0.0, 0.0]
        other_liab = [0.0, 0.0, 0.0]
        capex = [round(noi * 0.045, 2) for noi in net_op_inc]

        price, shares = self._bank_quote(entity, fx)
        from src.ingestion import market_beta

        beta = market_beta.measure_beta(entity.ticker) or market_beta.assumed_beta(ASSUMED_BANK_BETA)
        source_label = f"Yahoo Finance Live Quote + {entity.regulatory_regime or 'Basel III'} Bank Lake. {beta.source}"
        tier_label = "Tier 1 (Live Bank Quote + Basel III Lake)"

        payload = {
            "entity_id": entity.entity_id,
            "name": entity.name,
            "ticker": entity.ticker,
            "is_public": True,
            "entity_type": entity.entity_type.value,
            "model_archetype": ModelArchetype.BANK_FI.value,
            "valuation_basis": "excess_return_and_pb",
            "currency": entity.currency,
            "currency_unit": unit_label,
            "shares_unit": "Crores" if entity.currency == "INR" else "Billions",
            "standard": entity.accounting_standard,
            "fy_end_month": 3 if entity.region == "INDIA" else 12,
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
            "shares_outstanding": shares,
            "current_market_price": price,
            "beta": beta.value,
            "peer_tickers": entity.peer_tickers,
            "bank_metrics": {
                "nim_pct": nim_pct,
                "efficiency_ratio_pct": round(eff_ratio * 100.0, 1),
                "cet1_pct": cet1_pct,
                "credit_cost_bps": credit_bps,
                "ldr_pct": ldr_pct,
                "roe_pct": roe_pct,
                "gsib_bucket": entity.gsib_bucket,
                "regulatory_regime": entity.regulatory_regime,
            },
            "data_source": source_label,
        }
        return payload, tier_label, source_label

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
