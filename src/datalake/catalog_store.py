"""
src/datalake/catalog_store.py — Fast (<50ms) Institutional Data Lake Catalog Store.
Loads Global Banks (G-SIBs & Majors), Fortune 500 / Global 500, Top 100 Champions,
and Big-4 Private Advisory Benchmarks into an indexed in-memory + SQLite/Parquet store.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.datalake.parquet_io import write_catalog_parquet
from src.datalake.schemas import EntityType, ModelArchetype, UniverseEntity

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
SEEDS_DIR = PROJECT_ROOT / "data" / "lake" / "seeds"
LAKE_CATALOG_PARQUET = PROJECT_ROOT / "data" / "lake" / "catalog" / "entities.parquet"
# Lenders and a bank-owning broker that are not called banks. Valued on their equity, as banks are.
LENDERS = frozenset({"AXP", "BAJFINANCE.NS", "SCHW"})


def _normalize_text(value: Optional[str]) -> str:
    return (value or "").strip().lower()


class DataLakeCatalog:
    """Thread-safe, zero-network-at-boot catalog over 500+ global equities, banks, and Big-4 benchmarks."""

    def __init__(self, seeds_dir: Path = SEEDS_DIR) -> None:
        self.seeds_dir = seeds_dir
        self._entities: Dict[str, UniverseEntity] = {}
        self._ticker_index: Dict[str, str] = {}
        self._loaded = False

    def ensure_loaded(self) -> None:
        if self._loaded:
            return
        self.reload()

    def reload(self) -> None:
        entities: Dict[str, UniverseEntity] = {}
        ticker_index: Dict[str, str] = {}

        # 1. Load Legacy Top 100 + Extra Contenders first as base public equities
        try:
            from src.ingestion.market_universe import EXTRA_CONTENDER_CHAMPIONS, SEED_TOP_100_CHAMPIONS

            for idx, item in enumerate(SEED_TOP_100_CHAMPIONS + EXTRA_CONTENDER_CHAMPIONS, start=1):
                ticker = str(item.get("ticker", "")).strip()
                if not ticker:
                    continue
                country = str(item.get("country", "US"))
                region = (
                    "INDIA" if country == "India"
                    else ("US" if country in {"US", "USA", "Canada"}
                          else ("UK_EU" if country in {"UK", "France", "Germany", "Switzerland", "Netherlands", "Denmark", "Ireland", "Spain", "Italy"}
                                else "APAC"))
                )
                prefix = "IN" if region == "INDIA" else ("US" if region == "US" else ("EU" if region == "UK_EU" else "AP"))
                entity_id = f"{prefix}:{ticker}"
                tags = ["top100"] if idx <= 100 else ["contender"]
                if country == "US":
                    tags.append("fortune500")
                tags.append("global500")
                is_bank = "bank" in str(item.get("name", "")).lower() or ticker in {
                    "JPM", "BAC", "WFC", "C", "GS", "MS", "HSBA.L", "HDFCBANK.NS", "ICICIBANK.NS", "SBIN.NS", "RY.TO"
                }
                ent = UniverseEntity(
                    entity_id=entity_id,
                    name=str(item.get("name", ticker)),
                    entity_type=EntityType.GLOBAL_BANK if is_bank else EntityType.PUBLIC_EQUITY,
                    model_archetype=ModelArchetype.BANK_FI if is_bank else ModelArchetype.CORPORATE,
                    is_public=True,
                    ticker=ticker,
                    exchange=item.get("exchange"),
                    country=country,
                    region=region,
                    currency=str(item.get("currency", "USD")),
                    accounting_standard="IND_AS" if country == "India" else ("US_GAAP" if country == "US" else "IFRS"),
                    gics_sector=str(item.get("sector", "Information Technology")),
                    sub_industry=str(item.get("sub_industry", "")),
                    universe_tags=tags,
                    market_cap_usd=float(item.get("market_cap_usd") or 0.0) or None,
                    data_source="Parvouch Top 100 Champions",
                )
                entities[entity_id] = ent
                ticker_index[ticker.upper()] = entity_id
        except Exception as exc:
            logger.warning("Could not import SEED_TOP_100_CHAMPIONS during lake load: %s", exc)

        # 2. Load Authoritative Data Lake Seeds (Global Banks, Fortune/Global 500, Big-4 Advisory)
        seed_files = [
            ("fortune_global_500.json", EntityType.PUBLIC_EQUITY, ModelArchetype.CORPORATE),
            ("fortune500_constituents.json", EntityType.PUBLIC_EQUITY, ModelArchetype.CORPORATE),
            ("global_banks_gsib.json", EntityType.GLOBAL_BANK, ModelArchetype.BANK_FI),
            ("big4_advisory_benchmarks.json", EntityType.PRIVATE_ADVISORY_BENCHMARK, ModelArchetype.ADVISORY_PARTNERSHIP),
        ]
        for filename, default_type, default_arch in seed_files:
            path = self.seeds_dir / filename
            if not path.is_file():
                continue
            try:
                rows = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(rows, list):
                    continue
                for raw in rows:
                    if not isinstance(raw, dict) or not raw.get("entity_id"):
                        continue
                    payload = dict(raw)
                    payload.setdefault("entity_type", default_type.value)
                    payload.setdefault("model_archetype", default_arch.value)
                    ent = UniverseEntity(**payload)
                    existing = entities.get(ent.entity_id)
                    if existing:
                        merged_tags = list(dict.fromkeys([*existing.universe_tags, *ent.universe_tags]))
                        ent.universe_tags = merged_tags
                        if ent.market_cap_usd is None:
                            ent.market_cap_usd = existing.market_cap_usd
                    entities[ent.entity_id] = ent
                    if ent.ticker:
                        ticker_index[ent.ticker.upper()] = ent.entity_id
            except Exception as exc:
                logger.warning("Failed loading Data Lake seed %s: %s", filename, exc)

        # 3. Lenders are listed with ordinary companies above, but their accounts are a bank's.
        for entity_id, ent in entities.items():
            if ent.ticker in LENDERS:
                entities[entity_id] = ent.model_copy(update={"model_archetype": ModelArchetype.BANK_FI})

        self._entities = entities
        self._ticker_index = ticker_index
        self._loaded = True

    def count(self) -> int:
        self.ensure_loaded()
        return len(self._entities)

    def get(self, entity_id_or_ticker: str) -> Optional[UniverseEntity]:
        self.ensure_loaded()
        key = (entity_id_or_ticker or "").strip()
        if not key:
            return None
        if key in self._entities:
            return self._entities[key]
        upper = key.upper()
        for eid, ent in self._entities.items():
            if eid.upper() == upper:
                return ent
        mapped = self._ticker_index.get(upper)
        if mapped:
            return self._entities.get(mapped)
        # Fallback match on name or stripped ticker suffix
        norm = _normalize_text(key)
        for ent in self._entities.values():
            if _normalize_text(ent.name) == norm:
                return ent
        return None

    def query(
        self,
        *,
        q: str = "",
        universe_tag: Optional[str] = None,
        entity_type: Optional[str] = None,
        model_archetype: Optional[str] = None,
        sector: Optional[str] = None,
        region: Optional[str] = None,
        offset: int = 0,
        limit: int = 50,
    ) -> Dict[str, Any]:
        self.ensure_loaded()
        q_norm = _normalize_text(q)
        tag_norm = _normalize_text(universe_tag)
        type_norm = _normalize_text(entity_type)
        arch_norm = _normalize_text(model_archetype)
        sec_norm = _normalize_text(sector)
        reg_norm = _normalize_text(region)

        matched: List[tuple[int, UniverseEntity]] = []
        for ent in self._entities.values():
            if tag_norm and tag_norm not in [_normalize_text(t) for t in ent.universe_tags]:
                continue
            if type_norm and _normalize_text(ent.entity_type.value) != type_norm:
                continue
            if arch_norm and _normalize_text(ent.model_archetype.value) != arch_norm:
                continue
            if sec_norm and sec_norm != "all" and _normalize_text(ent.gics_sector) != sec_norm:
                continue
            if reg_norm and reg_norm != "all" and _normalize_text(ent.region) != reg_norm:
                continue

            score = 0
            if q_norm:
                t_norm = _normalize_text(ent.ticker)
                n_norm = _normalize_text(ent.name)
                id_norm = _normalize_text(ent.entity_id)
                sub_norm = _normalize_text(ent.sub_industry)
                if t_norm == q_norm or id_norm == q_norm:
                    score = 100
                elif t_norm.startswith(q_norm):
                    score = 80
                elif n_norm.startswith(q_norm):
                    score = 70
                elif q_norm in t_norm or q_norm in n_norm or q_norm in sub_norm:
                    score = 50
                else:
                    continue
            matched.append((score, ent))

        matched.sort(
            key=lambda pair: (
                -pair[0],
                pair[1].fortune_rank if pair[1].fortune_rank is not None else 999999,
                -(pair[1].market_cap_usd or pair[1].annual_revenue_usd or 0.0),
                pair[1].name,
            )
        )
        total = len(matched)
        sliced = [pair[1].model_dump(mode="json") for pair in matched[offset : offset + limit]]
        return {
            "total": total,
            "offset": offset,
            "limit": limit,
            "items": sliced,
        }

    def list_advisory_benchmarks(self) -> List[Dict[str, Any]]:
        return self.query(entity_type=EntityType.PRIVATE_ADVISORY_BENCHMARK.value, limit=25)["items"]

    def summary_stats(self) -> Dict[str, Any]:
        self.ensure_loaded()
        all_ents = list(self._entities.values())
        return {
            "total_entities": len(all_ents),
            "public_equities": sum(1 for e in all_ents if e.entity_type == EntityType.PUBLIC_EQUITY),
            "global_banks": sum(1 for e in all_ents if e.entity_type == EntityType.GLOBAL_BANK),
            "private_advisory_benchmarks": sum(
                1 for e in all_ents if e.entity_type == EntityType.PRIVATE_ADVISORY_BENCHMARK
            ),
            "fortune500_tagged": sum(1 for e in all_ents if "fortune500" in e.universe_tags),
            "global500_tagged": sum(1 for e in all_ents if "global500" in e.universe_tags),
            "gsib_count": sum(1 for e in all_ents if e.gsib_bucket is not None),
        }

    def export_parquet(self, output_path: Path = LAKE_CATALOG_PARQUET) -> Path:
        self.ensure_loaded()
        payload = [ent.model_dump(mode="json") for ent in self._entities.values()]
        return write_catalog_parquet(payload, output_path)


institutional_catalog = DataLakeCatalog()
