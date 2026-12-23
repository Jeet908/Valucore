"""The bear, base and bull cards on the app page, for one listed company a day."""
from __future__ import annotations

from typing import Any, Dict, Mapping

from financial_engine.core.types import ScenarioType
from financial_engine.engine import FinancialModel
from financial_engine.simulation.scenarios import ScenarioOutcome


def _card(outcome: ScenarioOutcome, base_price: float) -> Dict[str, float]:
    """Only what the model gave for this scenario."""
    return {
        "price": round(outcome.value_per_share, 2),
        "vs_base_pct": round((outcome.value_per_share / base_price - 1.0) * 100.0, 1),
        "wacc_pct": round(outcome.wacc * 100.0, 1),
        "rev_growth_pct": round(outcome.revenue_cagr * 100.0, 1),
        "ebitda_margin_pct": round(outcome.ebitda_margin * 100.0, 1),
    }


def preview_payload(model: FinancialModel, company: Mapping[str, Any], as_of: str) -> Dict[str, Any]:
    """The three cards; the model must have been solved with its scenarios."""
    outcomes = {outcome.scenario_type: outcome for outcome in model.scenarios.scenarios}
    base_price = outcomes[ScenarioType.BASE].value_per_share
    return {
        "status": "success",
        "as_of_date": as_of,
        "ticker": company["ticker"],
        "name": company.get("name", company["ticker"]),
        "currency": company.get("currency", "USD"),
        "bear": _card(outcomes[ScenarioType.BEAR], base_price),
        "base": _card(outcomes[ScenarioType.BASE], base_price),
        "bull": _card(outcomes[ScenarioType.BULL], base_price),
    }
