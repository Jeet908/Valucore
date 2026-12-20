"""
Global Event-Driven Regulatory Ingestion Mesh.
Industry benchmarks (margins, working-capital days, ROIC, EV multiples) come from
Aswath Damodaran's public industry datasets via financial_engine.benchmarks; every
figure carries its source file and date. A sector with no matching industry gets
no benchmark rather than a default.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from src.observability.telemetry import (
    record_pipeline_duration,
    trace_span,
)
from financial_engine.benchmarks import dataset, industry_benchmark, region_key

logger = logging.getLogger(__name__)

class RegulatoryDataMesh:
    """
    Reports the bundled industry benchmark dataset by region. It fetches no
    filings: the earlier SEC EDGAR, Screener and Companies House poll methods
    returned hard-coded figures and were removed.
    """

    def __init__(self, session=None):
        self._session = session

    def sync_all_regions(self, as_of_date: Optional[str] = None) -> Dict[str, Any]:
        """
        Reports the benchmark dataset in use. Benchmarks are Damodaran's published
        industry figures, updated by rebuilding financial_engine/benchmarks/damodaran.json
        (scripts/build_damodaran_benchmarks.py), so there is nothing to copy into the database.
        """
        t0 = time.time()
        data = dataset()
        benchmarks: List[Dict[str, Any]] = []
        with trace_span("regulatory_mesh.sync", {"as_of_date": as_of_date or ""}):
            for region, reg in data["regions"].items():
                benchmarks.append({
                    "region": region,
                    "sample": reg["sample"],
                    "as_of_date": reg["updated"],
                    "industries": len(reg["industries"]),
                    "file_dates": {k: f["updated"] for k, f in reg["files"].items()},
                    "source_sha256": {k: f["sha256"] for k, f in reg["files"].items()},
                })
        duration_ms = (time.time() - t0) * 1000.0
        record_pipeline_duration(duration_ms, success=True, attributes={"mesh": "regulatory_mesh"})
        return {
            "status": "success",
            "source": data["source"],
            "duration_ms": round(duration_ms, 2),
            "total_benchmarks_synced": sum(b["industries"] for b in benchmarks),
            "benchmarks": benchmarks,
        }


def get_live_benchmark_multiples(region: str, sector: str) -> Dict[str, Any]:
    """
    Damodaran industry benchmarks for a region and sector, with their source.
    "available" is False (and every figure None) when the sector matches no industry.
    """
    bench = industry_benchmark(region, sector)
    if not bench:
        return {
            "available": False,
            "region": region_key(region) or region,
            "sector": sector,
            "industry": None,
            "as_of_date": None,
            "source": None,
            "peers": [],
            "industry_ev_ebitda": None,
            "industry_ev_sales": None,
            "industry_beta": None,
            "benchmarks": {},
        }
    return {
        "available": True,
        "region": bench["region"],
        "sector": sector,
        "industry": bench["industry"],
        "sample": bench["sample"],
        "firms": bench["firms"],  # the margin file's sample
        "ev_ebitda_firms": bench["ev_ebitda_firms"],
        "file_dates": {k: f["updated"] for k, f in bench["files"].items()},
        "as_of_date": bench["as_of_date"],
        "source": bench["source"],
        "source_page": bench["source_page"],
        "method": bench["method"],
        "files": bench["files"],
        # Damodaran publishes industry aggregates, not a peer list.
        "peers": [],
        "industry_ev_ebitda": bench["ev_ebitda"],
        "industry_ev_sales": bench["ev_sales"],
        "industry_beta": bench["beta"],
        "benchmarks": {
            "dso": bench["dso_days"],
            "dio": bench["dio_days"],
            "dpo": bench["dpo_days"],
            "ccc": bench["ccc_days"],
            "ebitda_margin": bench["ebitda_margin_pct"],
            "roic": bench["roic_pct"],
            "roic_wacc_spread_bps": bench["roic_wacc_spread_bps"],
        },
    }
