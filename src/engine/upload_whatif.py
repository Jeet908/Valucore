"""
upload_whatif.py - What-if runs and diagnostics for uploaded accounts.

Both use the inputs the issued valuation was run on, saved with the job, and the same
engine. Nothing is filled in: a line the accounts lack stays missing.
"""
from __future__ import annotations

import json
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from financial_engine.reporting.pain_points import diagnose, diagnose_pain_points
from src.engine.drivers import ProjectedDrivers
from src.engine.model3s import _last
from src.engine.orchestrator import ModelOrchestrator, _to_hist_dict, valuation_date_net_debt

UPLOAD_MODEL_FILE = "upload_model.json"
BALANCE_TOLERANCE = 1e-4
MAX_MARGIN = 0.99

# The reported lines each diagnostic needs. Without them it is left out, not computed from zeros.
_SECTION_LINES = {
    "Working Capital & CCC": ("cogs", "receivables", "inventory", "payables"),
    "Operating Margins": ("cogs", "ebitda"),
    "Capital Allocation": ("ebit", "tax", "pbt", "debt", "total_equity"),
}


def save_upload_model(workspace: Path, normalized: Any, base_scenario: Dict[str, Any]) -> None:
    """Save the Base scenario's own inputs beside the job."""
    payload = {
        "historicals": _to_hist_dict(normalized),
        "drivers": asdict(base_scenario["drivers"]),
        "valuation_inputs": base_scenario["valuation_inputs"],
        "n_years": len(base_scenario["model_output"].periods),
    }
    (workspace / UPLOAD_MODEL_FILE).write_text(json.dumps(payload, indent=2), encoding="utf-8")


def load_upload_model(workspace: Path) -> Optional[Dict[str, Any]]:
    path = workspace / UPLOAD_MODEL_FILE
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def _solve(saved: Dict[str, Any], drivers: ProjectedDrivers, hist: Dict[str, Any]) -> Dict[str, float]:
    engine, vi = ModelOrchestrator(), saved["valuation_inputs"]
    model = engine.model3s.build(hist, drivers, n_years=saved["n_years"])
    wacc = vi.get("discount_rate_set") or engine.dcf_engine.compute_wacc(
        equity_risk_premium=vi["equity_risk_premium"], beta=vi["beta"], risk_free=vi["risk_free_rate"],
        pretax_cod=vi["pretax_cost_of_debt"], tax_rate=drivers.effective_tax_rate, debt_weight=vi["debt_weight"],
    )
    ufcf = engine.dcf_engine.compute_ufcf(model)
    terminal = engine.dcf_engine.compute_terminal_value(
        ufcf, wacc, vi["terminal_growth_rate"],
        year_after=engine.dcf_engine.year_after_forecast(model, drivers.depreciation_rate),
    )
    dcf = engine.dcf_engine.compute_dcf(
        ufcf, terminal, wacc, periods=model.periods,
        shares=vi["shares_outstanding"], net_debt=valuation_date_net_debt(hist),
    )
    return {
        "enterprise_value": dcf["enterprise_value"],
        "equity_value": dcf["equity_value"],
        "value_per_share": dcf["price_per_share"],
        "fcff_total": sum(ufcf),
        "wacc": wacc,
        "max_discrepancy": max(abs(a - b) for a, b in zip(model.bs_total_assets, model.bs_total_liab_equity)),
    }


def solve_base(saved: Dict[str, Any]) -> Dict[str, float]:
    """The issued valuation, repeated from its saved inputs."""
    return _solve(saved, ProjectedDrivers(**saved["drivers"]), saved["historicals"])


def solve_what_if(
    saved: Dict[str, Any],
    dso: Optional[float] = None,
    dio: Optional[float] = None,
    dpo: Optional[float] = None,
    margin_uplift_bps: Optional[float] = None,
    debt_paydown: Optional[float] = None,
) -> Tuple[Dict[str, float], Dict[str, float]]:
    """The valuation with the levers applied, and the levers as applied."""
    drivers, hist = ProjectedDrivers(**saved["drivers"]), saved["historicals"]
    applied: Dict[str, float] = {}
    for lever, field, value in (("target_dso_days", "dso_days", dso), ("target_dio_days", "dii_days", dio),
                                ("target_dpo_days", "dpo_days", dpo)):
        if value is not None:
            drivers = replace(drivers, **{field: float(value)})
            applied[lever] = value
    if margin_uplift_bps:
        uplift = margin_uplift_bps / 10000.0
        drivers = replace(drivers, avg_ebitda_margin=min(drivers.avg_ebitda_margin + uplift, MAX_MARGIN),
                          avg_gross_margin=min(drivers.avg_gross_margin + uplift, MAX_MARGIN))
        applied["ebitda_margin_uplift_bps"] = margin_uplift_bps
    if debt_paydown:
        debt, cash = _last(hist.get("debt")), _last(hist.get("cash"))
        # Paid from cash the company has, against debt it owes, so net debt does not move.
        paid = max(0.0, min(float(debt_paydown), debt, cash))
        if paid:
            hist = {**hist, "debt": [*hist["debt"][:-1], debt - paid], "cash": [*hist["cash"][:-1], cash - paid]}
        applied["debt_paydown_amount"] = paid
    return _solve(saved, drivers, hist), applied


def diagnose_upload(saved: Dict[str, Any], benchmark: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Diagnostics from reported lines only, with the sections that could not be computed named."""
    base = solve_base(saved)
    data: Dict[str, Any] = {k: v for k, v in saved["historicals"].items()
                            if isinstance(v, list) and any(isinstance(x, (int, float)) for x in v)}
    available = [name for name, lines in _SECTION_LINES.items() if all(line in data for line in lines)]
    if "tax" in data and "pbt" in data and _last(data["pbt"]) > 0:
        data["tax_rate"] = _last(data["tax"]) / _last(data["pbt"])
    if "debt" in data:
        data["total_debt"] = data["debt"]
    data["enterprise_value"] = base["enterprise_value"]

    report = diagnose(data, wacc=base["wacc"])
    if not report.roic.available:
        available = [name for name in available if name != "Capital Allocation"]
    items: List[Dict[str, Any]] = [
        item for item in diagnose_pain_points(data, wacc=base["wacc"], peer_benchmark=benchmark)
        if item["category"] in available
    ]
    complete = len(available) == len(_SECTION_LINES)
    return {
        "pain_points": [{**item, "priority_rank": rank} for rank, item in enumerate(items, start=1)],
        "sections_not_available": [name for name in _SECTION_LINES if name not in available],
        # A score or a top priority over missing sections would read them as healthy.
        "overall_health_score": round(report.overall_health_score, 1) if complete else None,
        "top_recommendation": report.top_recommendation if complete else "",
        "roic_wacc_spread_bps": round(report.roic.spread_pct * 100.0, 1) if report.roic.available else None,
    }
