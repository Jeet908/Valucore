"""
src/datalake/schemas.py — Canonical Pydantic v2 contracts for the Parvouch Institutional Data Lake.
Covers Public Equities (Top 100 / Fortune 500 / Global 500), Global Banks (G-SIBs & Regional Majors),
and Private Advisory Benchmarks (Big-4 Partnerships with ticker=None, is_public=False).
"""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, model_validator


class EntityType(str, Enum):
    PUBLIC_EQUITY = "public_equity"
    GLOBAL_BANK = "global_bank"
    PRIVATE_ADVISORY_BENCHMARK = "private_advisory_benchmark"


class ModelArchetype(str, Enum):
    CORPORATE = "corporate"
    BANK_FI = "bank_fi"
    ADVISORY_PARTNERSHIP = "advisory_partnership"


class UniverseEntity(BaseModel):
    entity_id: str
    name: str
    entity_type: EntityType = EntityType.PUBLIC_EQUITY
    model_archetype: ModelArchetype = ModelArchetype.CORPORATE
    is_public: bool = True
    ticker: Optional[str] = None
    exchange: Optional[str] = None
    cik: Optional[str] = None
    lei: Optional[str] = None
    country: str = "US"
    region: str = "US"
    currency: str = "USD"
    accounting_standard: str = "US_GAAP"
    gics_sector: str = "Information Technology"
    sub_industry: str = ""
    universe_tags: List[str] = Field(default_factory=list)
    market_cap_usd: Optional[float] = None
    annual_revenue_usd: Optional[float] = None
    fortune_rank: Optional[int] = None
    global500_rank: Optional[int] = None
    gsib_bucket: Optional[int] = None
    regulatory_regime: Optional[str] = None
    valuation_basis: str = "per_share_equity"
    benchmark_only_notice: Optional[str] = None
    peer_tickers: List[str] = Field(default_factory=list)
    bank_profile: Optional[Dict[str, Any]] = None
    advisory_profile: Optional[Dict[str, Any]] = None
    hydration_status: str = "seeded"
    last_hydrated_at: Optional[datetime] = None
    data_source: str = "Parvouch Institutional Data Lake"

    @model_validator(mode="after")
    def _enforce_private_partnership_invariants(self) -> "UniverseEntity":
        if not self.is_public or self.entity_type == EntityType.PRIVATE_ADVISORY_BENCHMARK:
            self.is_public = False
            self.ticker = None
            self.market_cap_usd = None
            self.valuation_basis = "enterprise_value_only"
            if not self.benchmark_only_notice:
                self.benchmark_only_notice = (
                    "Private global multidisciplinary partnership; no public equity listing or share price. "
                    "Valuation reflects implied Enterprise Value via FCFF DCF and public advisory peer comps."
                )
        return self


class HydrationResult(BaseModel):
    entity_id: str
    model_archetype: ModelArchetype
    data_tier: str
    source_system: str
    source_sha256: str
    hydrated_at: datetime
    company_data: Dict[str, Any]
    warnings: List[str] = Field(default_factory=list)
