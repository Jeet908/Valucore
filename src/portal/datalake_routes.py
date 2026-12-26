"""
src/portal/datalake_routes.py — FastAPI Router for the Parvouch Institutional Data Lake.
Exposes paginated search & filtering across Global Banks, Fortune/Global 500, Top 100,
and Big-4 Private Advisory Benchmarks, plus on-demand entity hydration.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse

from src.datalake.catalog_store import institutional_catalog
from src.datalake.hydrator import entity_hydrator
from src.ingestion.live_web_scraper import LiveDataUnavailable

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/datalake", tags=["Institutional Data Lake"])


@router.get("/stats")
def get_datalake_stats():
    return {
        "status": "success",
        "stats": institutional_catalog.summary_stats(),
    }


@router.get("/entities")
def list_datalake_entities(
    q: str = Query(default="", max_length=64),
    universe_tag: str | None = Query(default=None, description="top100, fortune500, global500, global_banks, gsib, big4_advisory"),
    entity_type: str | None = Query(default=None, description="public_equity, global_bank, private_advisory_benchmark"),
    model_archetype: str | None = Query(default=None, description="corporate, bank_fi, advisory_partnership"),
    sector: str | None = Query(default=None),
    region: str | None = Query(default=None),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
):
    res = institutional_catalog.query(
        q=q,
        universe_tag=universe_tag,
        entity_type=entity_type,
        model_archetype=model_archetype,
        sector=sector,
        region=region,
        offset=offset,
        limit=limit,
    )
    return {"status": "success", **res}


@router.get("/benchmarks/advisory")
def list_advisory_benchmarks():
    items = institutional_catalog.list_advisory_benchmarks()
    return {
        "status": "success",
        "total": len(items),
        "notice": "Private global partnerships (Big-4). Valuations are Enterprise-Value-only with no public stock price.",
        "items": items,
    }


@router.get("/entities/{entity_id}")
def get_datalake_entity(entity_id: str):
    ent = institutional_catalog.get(entity_id)
    if ent is None:
        raise HTTPException(status_code=404, detail=f"Entity '{entity_id}' not found in Institutional Data Lake.")
    return {
        "status": "success",
        "entity": ent.model_dump(mode="json"),
    }


@router.post("/hydrate/{entity_id}")
def hydrate_datalake_entity(entity_id: str, force: bool = Query(default=False)):
    ent = institutional_catalog.get(entity_id)
    if ent is None:
        raise HTTPException(status_code=404, detail=f"Entity '{entity_id}' not found in Institutional Data Lake.")
    try:
        hydrated = entity_hydrator.hydrate(ent, force_refresh=force)
    except LiveDataUnavailable as exc:
        logger.warning("Hydration unavailable for %s: %s", ent.entity_id, exc)
        return JSONResponse(status_code=422 if exc.lasting_reason else 503, content={
            "status": "unavailable",
            "error_code": exc.code,
            "entity_id": ent.entity_id,
            "detail": exc.lasting_reason
            or "No live or saved filings are available for this company right now. Try again in a few minutes.",
        })
    return {
        "status": "success",
        "entity_id": hydrated.entity_id,
        "model_archetype": hydrated.model_archetype.value,
        "data_tier": hydrated.data_tier,
        "source_system": hydrated.source_system,
        "source_sha256": hydrated.source_sha256,
        "company_data": hydrated.company_data,
    }
