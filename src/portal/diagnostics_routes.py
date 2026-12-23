"""
Decision & What-If Alpha Endpoints.
Provides machine-readable C-Suite diagnostics, peer benchmarking,
and deterministic what-if scenario simulations with zero-error invariant verification.
"""
from __future__ import annotations

import copy
import json
import logging
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from financial_engine.core.config import ModelConfiguration
from financial_engine.engine import FinancialEngine
from financial_engine.benchmarks import region_for_currency
from financial_engine.reporting.pain_points import diagnose_pain_points
from financial_engine.valuation.bank_model import is_bank_model
from src.engine.balance_check import BALANCE_TOLERANCE
from src.engine.upload_whatif import diagnose_upload, load_upload_model, solve_base, solve_what_if
from src.mesh.regulatory_mesh import get_live_benchmark_multiples

from .database import (
    Job,
    get_db,
    get_tenant_job,
    record_api_usage,
    utc_now,
)
from .dependencies import AuthContext, authenticate_request, require_diagnostics_read
from .security import check_csrf

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/diagnostics", tags=["diagnostics"])


class WhatIfRequest(BaseModel):
    job_id: str
    target_dso_days: Optional[float] = Field(None, ge=1.0, le=365.0, description="Target Days Sales Outstanding")
    target_dio_days: Optional[float] = Field(None, ge=1.0, le=365.0, description="Target Days Inventory Outstanding")
    target_dpo_days: Optional[float] = Field(None, ge=1.0, le=365.0, description="Target Days Payable Outstanding")
    ebitda_margin_uplift_bps: Optional[float] = Field(None, ge=0.0, le=3000.0, description="EBITDA Margin uplift in basis points (e.g. 250 for +2.5%)")
    debt_paydown_amount: Optional[float] = Field(None, ge=0.0, description="Debt paydown in reporting currency")


INPUTS_GONE = ("The inputs behind this valuation are no longer stored, so it cannot be re-run. "
               "Run the valuation again, then retry.")


def _saved_upload_for_job(job: Job) -> Optional[Dict[str, Any]]:
    """The inputs an uploaded-accounts valuation was issued on, or None for any other job."""
    if not job.workspace_path:
        return None
    try:
        return load_upload_model(Path(job.workspace_path))
    except (OSError, ValueError) as exc:
        logger.warning("Could not load the saved upload model for %s: %s", job.id, exc)
        return None


def _resolve_base_config_for_job(job: Job) -> ModelConfiguration:
    """The listed company's own configuration. Without it the request is refused: another
    company's figures must never appear under this company's name."""
    inputs_dir = Path(job.workspace_path) / "inputs" if job.workspace_path else None
    if inputs_dir and inputs_dir.is_dir():
        for cand in sorted(inputs_dir.glob("*_live_config.json")):
            try:
                return ModelConfiguration.from_json_file(cand)
            except Exception as exc:
                logger.warning("Could not load live config %s: %s", cand, exc)
    raise HTTPException(status_code=409, detail=INPUTS_GONE)


def _refuse_bank(config: ModelConfiguration) -> None:
    """Working capital, inventory and debt levers do not describe a bank."""
    if is_bank_model(config):
        raise HTTPException(status_code=422, detail="Operating diagnostics are not available for banks.")


@router.get("/{job_id}")
def get_job_diagnostics(
    job_id: str,
    request: Request,
    auth: AuthContext = Depends(require_diagnostics_read),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """
    Machine-readable Decision & Alpha payload.
    Enforces strict tenant row isolation (or scoped API key with diagnostics:read).
    Returns overall health score, the sourced industry benchmark context, and ranked alpha prescriptions.
    """
    t0 = time.time()
    job = get_tenant_job(db, job_id, auth.tenant_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Valuation job not found.")

    res = json.loads(job.result_json) if job.result_json else {}
    company = res.get("company", {})
    region = region_for_currency(company.get("currency", "USD"))
    # No industry on the job means no benchmark, never a guessed one.
    sector = company.get("industry")

    # Damodaran industry figures for the company's region and sector
    benchmark = get_live_benchmark_multiples(region=region, sector=sector)
    saved = _saved_upload_for_job(job)
    if saved is not None:
        found = diagnose_upload(saved, benchmark)
    else:
        found = _diagnose_listed(_resolve_base_config_for_job(job), benchmark)
    pain_points = found["pain_points"]

    # Total alpha unlock, with what each part rests on, so a total built partly from
    # scenarios or with missing parts is never read as a full benchmark-backed estimate.
    alpha_breakdown = [_alpha_component(p) for p in pain_points]
    total_alpha_unlock_pct = round(sum(c["valuation_alpha_pct"] or 0.0 for c in alpha_breakdown), 2)

    compute_ms = (time.time() - t0) * 1000.0
    record_api_usage(
        db,
        tenant_id=auth.tenant_id,
        endpoint=f"/api/v1/diagnostics/{job_id}",
        http_status=200,
        api_key_id=getattr(auth.api_key, "id", None),
        job_id=job.id,
        compute_ms=compute_ms,
        billable_units=1,
    )

    return {
        "job_id": job.id,
        "tenant_id": auth.tenant_id,
        "company_name": company.get("name") or found.get("company_name"),
        "overall_health_score": found["overall_health_score"],
        "peer_benchmark_context": {
            "available": benchmark.get("available", False),
            "region": benchmark.get("region", region),
            "sector": sector,
            "industry": benchmark.get("industry"),
            # Firm counts and dates differ by source file.
            "margin_sample_firms": benchmark.get("firms"),
            "ev_ebitda_sample_firms": benchmark.get("ev_ebitda_firms"),
            "file_dates": benchmark.get("file_dates"),
            "as_of_date": benchmark.get("as_of_date"),
            "source": benchmark.get("source"),
            "source_page": benchmark.get("source_page"),
            "method": benchmark.get("method"),
            "files": benchmark.get("files"),
            "industry_ev_ebitda": benchmark.get("industry_ev_ebitda"),
            "benchmarks": benchmark.get("benchmarks", {}),
            # Earlier response fields, kept so existing clients still parse the response.
            # The industry figures above replace them: Damodaran publishes aggregates,
            # not a peer list or quartiles, so these stay empty.
            "peer_tickers": [],
            "median_ev_ebitda": None,
            "quartiles": {},
        },
        "roic_vs_wacc_spread_bps": found["roic_wacc_spread_bps"],
        "total_alpha_unlock_pct": total_alpha_unlock_pct,
        "alpha_unlock_breakdown": alpha_breakdown,
        "alpha_unlock_complete": (not found["sections_not_available"]
                                  and all(c["basis"] != "not_computed" for c in alpha_breakdown)),
        # Diagnostics left out because the accounts lack the lines they need.
        "sections_not_available": found["sections_not_available"],
        "pain_points": pain_points,
        "top_recommendation": found["top_recommendation"],
        "as_of": utc_now().isoformat(),
    }


def _diagnose_listed(config: ModelConfiguration, benchmark: Dict[str, Any]) -> Dict[str, Any]:
    _refuse_bank(config)
    model = FinancialEngine(config).solve(run_mc=False, run_scenarios=False)
    # The model's own report saw the full inputs; a second diagnosis of its summary cannot.
    report = model.pain_points or {}
    roic = report.get("roic") or {}
    spread = roic.get("spread_pct") if roic.get("available") else None
    return {
        "company_name": config.metadata.name,
        "pain_points": diagnose_pain_points(model, wacc=model.wacc, peer_benchmark=benchmark),
        "sections_not_available": [],
        "overall_health_score": round(float(report.get("overall_health_score", 0.0)), 1),
        "top_recommendation": report.get("top_recommendation", ""),
        "roic_wacc_spread_bps": round(spread * 100.0, 1) if spread is not None else None,
    }


def _alpha_component(item: dict) -> dict:
    """One pain point's share of the alpha total and its basis: an industry benchmark gap,
    a fixed model scenario (CCC compression, margin uplift), or not computed."""
    alpha = item.get("valuation_alpha_pct")
    if alpha is None:
        basis = "not_computed"
    elif item.get("category") == "Working Capital & CCC":
        basis = "scenario"
    elif item.get("industry_benchmark") is not None:
        basis = "industry_benchmark"
    else:
        basis = "scenario"
    return {"category": item.get("category"), "valuation_alpha_pct": alpha, "basis": basis}


def _listed_figures(model: Any) -> Dict[str, float]:
    return {
        "enterprise_value": float(model.enterprise_value),
        "equity_value": float(model.equity_value),
        "value_per_share": float(model.value_per_share),
        "fcff_total": float(sum(model.dcf_result.fcff)),
    }


def _what_if_listed(base_config: ModelConfiguration, payload: WhatIfRequest) -> tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any]]:
    """The listed company's value as issued, its value with the levers applied, and the levers."""
    _refuse_bank(base_config)
    base_model = FinancialEngine(base_config).solve(run_mc=False, run_scenarios=False)

    sim_config = copy.deepcopy(base_config)
    n_proj = len(sim_config.assumptions.revenue_growth)
    levers_applied: Dict[str, Any] = {}

    if payload.target_dso_days is not None:
        sim_config.assumptions.receivable_days = [float(payload.target_dso_days)] * n_proj
        levers_applied["target_dso_days"] = payload.target_dso_days

    if payload.target_dio_days is not None:
        sim_config.assumptions.inventory_days = [float(payload.target_dio_days)] * n_proj
        levers_applied["target_dio_days"] = payload.target_dio_days

    if payload.target_dpo_days is not None:
        sim_config.assumptions.payable_days = [float(payload.target_dpo_days)] * n_proj
        levers_applied["target_dpo_days"] = payload.target_dpo_days

    if payload.ebitda_margin_uplift_bps is not None and payload.ebitda_margin_uplift_bps > 0:
        uplift_decimal = payload.ebitda_margin_uplift_bps / 10000.0  # 250 bps -> 0.025
        if sim_config.assumptions.cogs_pct_revenue:
            sim_config.assumptions.cogs_pct_revenue = [
                max(0.10, c - uplift_decimal) for c in sim_config.assumptions.cogs_pct_revenue
            ]
        else:
            hist_gm = [
                (sim_config.historicals.revenue[i] - sim_config.historicals.cogs[i]) / sim_config.historicals.revenue[i]
                for i in range(len(sim_config.historicals.revenue))
            ]
            avg_cogs_pct = 1.0 - (sum(hist_gm) / len(hist_gm))
            sim_config.assumptions.cogs_pct_revenue = [
                max(0.10, avg_cogs_pct - uplift_decimal) for _ in range(n_proj)
            ]
        levers_applied["ebitda_margin_uplift_bps"] = payload.ebitda_margin_uplift_bps

    if payload.debt_paydown_amount is not None and payload.debt_paydown_amount > 0:
        history = sim_config.historicals
        # Paid from cash the company has, against debt it owes, so net debt does not move.
        paid = max(0.0, min(float(payload.debt_paydown_amount), history.debt[-1], history.cash[-1]))
        history.debt[-1] -= paid
        history.cash[-1] -= paid
        levers_applied["debt_paydown_amount"] = paid

    sim_model = FinancialEngine(sim_config).solve(run_mc=False, run_scenarios=False)
    audit = sim_model.audit_certificate
    simulated = {
        **_listed_figures(sim_model),
        "invariants_passed": audit.is_valid,
        "max_discrepancy": max((c.max_discrepancy for c in audit.checks), default=0.0),
    }
    return _listed_figures(base_model), simulated, levers_applied


@router.post("/what-if")
def simulate_what_if_alpha(
    payload: WhatIfRequest,
    request: Request,
    auth: AuthContext = Depends(require_diagnostics_read),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """
    Re-runs the issued valuation with the given operational levers, on the inputs it was issued on.
    Returns the issued and simulated EV, equity value, share price and 5-year FCFF, and the
    accounting check of the simulated model. Refuses (409) when those inputs are no longer stored.
    """
    if auth.auth_type == "session":
        check_csrf(request)

    t0 = time.time()
    job = get_tenant_job(db, payload.job_id, auth.tenant_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Valuation job not found.")

    saved = _saved_upload_for_job(job)
    if saved is not None:
        base = solve_base(saved)
        sim, levers_applied = solve_what_if(
            saved,
            dso=payload.target_dso_days,
            dio=payload.target_dio_days,
            dpo=payload.target_dpo_days,
            margin_uplift_bps=payload.ebitda_margin_uplift_bps,
            debt_paydown=payload.debt_paydown_amount,
        )
        sim = {**sim, "invariants_passed": sim["max_discrepancy"] < BALANCE_TOLERANCE,
               "max_discrepancy": round(sim["max_discrepancy"], 6)}
    else:
        base, sim, levers_applied = _what_if_listed(_resolve_base_config_for_job(job), payload)

    baseline_ev, sim_ev = base["enterprise_value"], sim["enterprise_value"]
    baseline_eq, sim_eq = base["equity_value"], sim["equity_value"]
    baseline_share_price, sim_share_price = base["value_per_share"], sim["value_per_share"]
    baseline_5yr_fcff, sim_5yr_fcff = base["fcff_total"], sim["fcff_total"]

    delta_ev = round(sim_ev - baseline_ev, 2)
    delta_eq = round(sim_eq - baseline_eq, 2)
    delta_price = round(sim_share_price - baseline_share_price, 2)
    delta_fcff = round(sim_5yr_fcff - baseline_5yr_fcff, 2)
    alpha_upside_pct = round(((sim_share_price / baseline_share_price - 1.0) * 100.0), 2) if baseline_share_price > 0 else None

    compute_ms = (time.time() - t0) * 1000.0
    record_api_usage(
        db,
        tenant_id=auth.tenant_id,
        endpoint="/api/v1/diagnostics/what-if",
        http_status=200,
        api_key_id=getattr(auth.api_key, "id", None),
        job_id=job.id,
        compute_ms=compute_ms,
        billable_units=2,
    )

    return {
        "status": "success",
        "job_id": job.id,
        "tenant_id": auth.tenant_id,
        "invariants_passed": sim["invariants_passed"],
        "max_discrepancy": sim["max_discrepancy"],
        "baseline": {
            "enterprise_value": round(baseline_ev, 2),
            "equity_value": round(baseline_eq, 2),
            "implied_share_price": round(baseline_share_price, 2),
            "5yr_cumulative_fcff": round(baseline_5yr_fcff, 2),
        },
        "simulated": {
            "enterprise_value": round(sim_ev, 2),
            "equity_value": round(sim_eq, 2),
            "implied_share_price": round(sim_share_price, 2),
            "5yr_cumulative_fcff": round(sim_5yr_fcff, 2),
        },
        "deltas": {
            "delta_enterprise_value": delta_ev,
            "delta_equity_value": delta_eq,
            "delta_implied_share_price": delta_price,
            "delta_5yr_cumulative_fcff": delta_fcff,
            "alpha_upside_pct": alpha_upside_pct,
        },
        "levers_applied": levers_applied,
        "compute_ms": round(compute_ms, 2),
    }
