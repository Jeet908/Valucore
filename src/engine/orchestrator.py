"""
orchestrator.py — ModelOrchestrator: end-to-end pipeline from input to EngineOutput.

Accepts either:
  (a) A NormalizedFinancials Pydantic object (from src.ingestion.normalizer), or
  (b) The legacy financial_engine.core.types dataclasses, or
  (c) A plain dict of historical financials.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Union

from src.engine.model3s import _last
from src.engine.history import complete_history, require_balance_sheet, require_operating_profit
from src.engine.upload_sensitivity import sensitivity_table
from src.engine.assumption_overrides import apply_driver_overrides, parse_overrides, resolve_rates


def valuation_date_net_debt(hist: dict) -> float:
    """Debt minus cash on the last actual balance sheet (the valuation date).

    Negative means net cash, which adds to equity value. Projected balances are
    not used: they include cash the forecast has not generated yet. A blank
    latest balance is not read as zero: like the forecast's seed, it uses the
    last year that has a value. A series with no values at all counts as zero.
    """
    return _last(hist.get("debt"), 0.0) - _last(hist.get("cash"), 0.0)


def _assumed_input_notes(vi: dict, set_by_valuer: set) -> List[str]:
    """Valuation inputs that come from neither the accounts nor the valuer."""
    notes = [f"The share count is not taken from the file: {vi['shares_outstanding']:g} shares are assumed, counted in "
             "the same unit as the amounts. The value per share depends directly on it."]
    if "discount_rate" not in set_by_valuer:
        notes.append(
            "The discount rate uses standard inputs, not figures from the file: "
            f"risk-free rate {vi['risk_free_rate'] * 100:g}%, equity risk premium {vi['equity_risk_premium'] * 100:g}%, "
            f"beta {vi['beta']:g}, cost of debt {vi['pretax_cost_of_debt'] * 100:g}%, "
            f"debt {vi['debt_weight'] * 100:g}% of capital.")
    if "terminal_growth" not in set_by_valuer:
        notes.append(f"Long-term growth of {vi['terminal_growth_rate'] * 100:g}% is a standard assumption.")
    return notes


def _to_hist_dict(data: Any) -> dict:
    """The input as a plain history, with the lines it implies worked out."""
    return complete_history(_as_dict(data))


def _as_dict(data: Any) -> dict:
    # Already a dict
    if isinstance(data, dict):
        return data

    # Try NormalizedFinancials (Pydantic model)
    try:
        from src.ingestion.normalizer import NormalizedFinancials
        if isinstance(data, NormalizedFinancials):
            return {
                "revenue": data.revenue,
                "cogs": data.cogs,
                "operating_costs": data.operating_costs,
                "other_income": data.other_income,
                "gross_profit": data.gross_profit,
                "ebitda": data.ebitda,
                "depreciation": data.depreciation,
                "ebit": data.ebit,
                "interest": data.interest,
                "pbt": data.pbt,
                "tax": data.tax,
                "pat": data.pat,
                "cash": data.cash,
                "receivables": data.receivables,
                "inventory": data.inventory,
                "net_fixed_assets": data.net_fixed_assets,
                "other_assets": data.other_assets or [],
                "payables": data.payables,
                "debt": data.debt,
                "other_liabilities": data.other_liabilities or [],
                "share_capital": data.share_capital,
                "retained_earnings": data.retained_earnings,
                "total_equity": data.total_equity,
                "total_liab_equity": data.total_liab_equity,
                "cfo": data.cfo,
                "cfi": data.cfi,
                "cff": data.cff,
                "capex": data.capex or [],
                "dividends": data.dividends or [],
                "periods": data.periods or [],
                "is_startup": data.is_startup,
                "history_notes": data.history_notes,
            }
    except ImportError:
        pass

    # Try legacy HistoricalFinancials dataclass
    try:
        from financial_engine.core.types import HistoricalFinancials
        if isinstance(data, HistoricalFinancials):
            return {
                "revenue": data.revenue,
                "cogs": data.cogs,
                "employee_costs": data.employee_costs,
                "other_expenses": data.other_expenses,
                "depreciation": data.depreciation,
                "interest": data.interest,
                "tax": data.tax,
                "cash": data.cash,
                "receivables": data.receivables,
                "inventory": data.inventory,
                "net_fixed_assets": data.net_fixed_assets,
                "payables": data.payables,
                "debt": data.debt,
                "share_capital": data.share_capital,
                "retained_earnings": data.retained_earnings,
                "dividends": data.dividends,
                "capex": [],
                "is_startup": False,
            }
    except ImportError:
        pass

    raise TypeError(f"Unsupported input type: {type(data)}")


class ModelOrchestrator:
    """Orchestrates the full 3-statement + DCF pipeline for all scenarios."""

    def __init__(self):
        from src.engine.drivers import DriverCalibrator
        from src.engine.model3s import ThreeStatementModel
        from src.engine.dcf import DCFEngine
        from src.engine.startup import StartupMetrics

        self.calibrator = DriverCalibrator()
        self.model3s = ThreeStatementModel()
        self.dcf_engine = DCFEngine()
        self.startup = StartupMetrics()

    def run(
        self,
        normalized_financials_or_hist: Any,
        scenarios: List[str] = None,
        n_years: int = 5,
        valuation_inputs: Optional[Any] = None,
        assumption_overrides: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """
        Run the full engine pipeline.

        Parameters
        ----------
        normalized_financials_or_hist : NormalizedFinancials | HistoricalFinancials | dict
        scenarios : list of scenario names (default: ["Base", "Bull", "Bear"])
        n_years : projection horizon in years
        valuation_inputs : ValuationInputs dataclass or dict (optional)

        Returns
        -------
        EngineOutput: dict keyed by scenario name, each value is a dict with:
            model_output, dcf_results, startup_metrics (if applicable), drivers
        """
        if scenarios is None:
            scenarios = ["Base", "Bull", "Bear"]

        hist = _to_hist_dict(normalized_financials_or_hist)
        is_startup = hist.get("is_startup", False)

        # Calibrate drivers
        overrides = parse_overrides(assumption_overrides)
        margin_given = any(o.field == "ebitda_margin" for o in overrides)
        if _last(hist.get("revenue")) > 0:  # accounts without sales are refused as such
            if not margin_given:
                require_operating_profit(hist)
            require_balance_sheet(hist)
        base_drivers, assumption_log = apply_driver_overrides(
            self.calibrator.calibrate(hist), overrides, margin_measured=any(v is not None for v in hist["ebitda"]))
        all_scenarios = self.calibrator.generate_scenarios(base_drivers)

        # Valuation inputs (defaults)
        if valuation_inputs is None:
            vi = {
                "risk_free_rate": 0.065,
                "beta": 0.90,
                "equity_risk_premium": 0.070,
                "pretax_cost_of_debt": 0.090,
                "debt_weight": 0.20,
                "terminal_growth_rate": 0.050,
                "shares_outstanding": 10.0,
                "exit_multiple_ev_ebitda": 8.0,
            }
        elif isinstance(valuation_inputs, dict):
            vi = valuation_inputs
        else:
            # Try dataclass
            vi = {
                "risk_free_rate": getattr(valuation_inputs, "risk_free_rate", 0.065),
                "beta": getattr(valuation_inputs, "beta", 0.90),
                "equity_risk_premium": getattr(valuation_inputs, "equity_risk_premium", 0.070),
                "pretax_cost_of_debt": getattr(valuation_inputs, "pretax_cost_of_debt", 0.090),
                "debt_weight": getattr(valuation_inputs, "debt_weight", 0.20),
                "terminal_growth_rate": getattr(valuation_inputs, "terminal_growth_rate", 0.050),
                "shares_outstanding": getattr(valuation_inputs, "shares_outstanding", 10.0),
                "exit_multiple_ev_ebitda": getattr(valuation_inputs, "exit_multiple_ev_ebitda", 8.0),
            }

        input_notes = _assumed_input_notes(vi, {o.field for o in overrides}) if valuation_inputs is None else []
        engine_output = {}

        for scenario_name in scenarios:
            if scenario_name not in all_scenarios:
                continue
            drivers = all_scenarios[scenario_name]

            # Build 3-statement model
            model_output = self.model3s.build(hist, drivers, scenario=scenario_name, n_years=n_years)

            # DCF
            wacc = self.dcf_engine.compute_wacc(
                equity_risk_premium=vi["equity_risk_premium"],
                beta=vi["beta"],
                risk_free=vi["risk_free_rate"],
                pretax_cod=vi["pretax_cost_of_debt"],
                tax_rate=drivers.effective_tax_rate,
                debt_weight=vi["debt_weight"],
            )
            ufcf = self.dcf_engine.compute_ufcf(model_output)
            year_after = self.dcf_engine.year_after_forecast(model_output, drivers.depreciation_rate)
            computed_wacc = wacc
            wacc, tgr, rate_log = resolve_rates(wacc, vi["terminal_growth_rate"], overrides)
            ebitda_terminal = model_output.is_ebitda[-1] if model_output.is_ebitda else None
            tv = self.dcf_engine.compute_terminal_value(
                ufcf, wacc, tgr,
                exit_multiple=vi["exit_multiple_ev_ebitda"],
                ebitda_terminal=ebitda_terminal,
                method="gordon",
                year_after=year_after,
            )
            dcf_results = self.dcf_engine.compute_dcf(
                ufcf, tv, wacc,
                periods=model_output.periods,
                shares=vi["shares_outstanding"],
                net_debt=valuation_date_net_debt(hist),
            )

            grid = sensitivity_table(ufcf, wacc, tgr, dcf_results["net_debt"], dcf_results["shares"], year_after)
            # The rates in use travel with the result, so no report has to guess them.
            dcf_results = {
                **dcf_results,
                "wacc": wacc,
                "terminal_growth_rate": tgr,
                "risk_free_rate": vi["risk_free_rate"],
                "erp": vi["equity_risk_premium"],
                "beta": vi["beta"],
                "cost_of_debt": vi["pretax_cost_of_debt"],
                "debt_weight": vi["debt_weight"],
                "equity_weight": 1.0 - vi["debt_weight"],
                **{f"sensitivity_{key}": value for key, value in grid.items()},
            }

            # Startup metrics
            startup_metrics = None
            if is_startup:
                startup_data = {
                    "arr_series": hist.get("arr_series", hist.get("revenue", [])),
                    "mrr_series": hist.get("mrr_series", [r / 12.0 for r in hist.get("revenue", [])]),
                    "cash_balance": (hist.get("cash") or [0.0])[-1],
                    "monthly_burn": abs((hist.get("cfo") or [0.0])[-1]) / 12.0,
                    "gross_margin": drivers.avg_gross_margin,
                    "churn_rate": hist.get("churn_rate", 0.02),
                    "new_customers": hist.get("new_customers", 1),
                    "total_customers": hist.get("total_customers", 1),
                    "sales_marketing_spend": hist.get("sales_marketing_spend", 0.0),
                    "expansion_arr": hist.get("expansion_arr", 0.0),
                    "churned_arr": hist.get("churned_arr", 0.0),
                }
                startup_metrics = self.startup.compute(startup_data)

            engine_output[scenario_name] = {
                "drivers": drivers,
                # How missing lines were worked out, and what had to be assumed.
                "model_notes": [*hist["history_notes"], *drivers.notes, *input_notes],
                "input_notes": input_notes,
                # The inputs in use, so the workbook can repeat the calculation.
                "valuation_inputs": {
                    **vi,
                    "terminal_growth_rate": tgr,
                    "discount_rate_set": 0.0 if wacc == computed_wacc else wacc,
                },
                "model_output": model_output,
                "wacc": wacc,
                "ufcf": ufcf,
                "year_after_forecast": year_after,
                "terminal_value": tv,
                "dcf_results": dcf_results,
                "sensitivity_wacc_tgr": grid["matrix"],
                "startup_metrics": startup_metrics,
                "assumption_log": [entry.to_dict() for entry in (assumption_log + rate_log)],
            }

        return engine_output
