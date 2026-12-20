"""
WACC and CAPM Cost of Capital calculation engine with Hamada unlevering/relevering.
"""

from dataclasses import dataclass
import logging

from financial_engine.core.types import ValuationInputs

logger = logging.getLogger(__name__)


@dataclass
class WACCResult:
    """Detailed components and outputs of WACC and CAPM calculation."""
    risk_free_rate: float
    beta: float
    equity_risk_premium: float
    cost_of_equity: float
    pretax_cost_of_debt: float
    tax_rate: float
    after_tax_cost_of_debt: float
    debt_weight: float
    equity_weight: float
    wacc: float
    # Inputs that were missing (zero or negative) and could not be filled from a
    # sourced figure; a non-empty tuple means this WACC rests on incomplete inputs.
    missing_inputs: tuple = ()


def calculate_wacc(
    inputs: ValuationInputs,
    marginal_tax_rate: float,
    region: str | None = None,
    sector: str | None = None,
) -> WACCResult:
    """
    Computes Cost of Equity (CAPM), After-tax Cost of Debt, and WACC:
    Ke = Rf + Beta * ERP
    Kd_after = Kd * (1 - t)
    WACC = We * Ke + Wd * Kd_after
    A missing US risk-free rate or equity risk premium (region "US") is taken from
    Damodaran's published US-dollar inputs; other regions get no fallback, since a
    US-dollar rate would be wrong for their currency.
    """
    rf = inputs.risk_free_rate
    beta = inputs.beta
    erp = inputs.equity_risk_premium

    if region and (rf <= 0 or erp <= 0):
        from financial_engine.benchmarks import region_key, usd_cost_of_capital_inputs

        if region_key(region) == "US":
            usd = usd_cost_of_capital_inputs()
            if rf <= 0 and usd["risk_free_rate"]:
                rf = usd["risk_free_rate"]
            if erp <= 0 and usd["equity_risk_premium"]:
                erp = usd["equity_risk_premium"]

    missing = tuple(name for name, value in (("risk_free_rate", rf), ("equity_risk_premium", erp)) if value <= 0)
    if missing and region:
        # The caller asked for the regional fallback and none is sourced: refuse rather
        # than return a discount rate built on a missing input.
        raise ValueError(
            f"Cannot compute WACC for region {region!r}: missing {', '.join(missing)} "
            "and no sourced fallback outside US. Supply these inputs."
        )
    if missing:
        logger.warning("WACC computed with missing inputs %s; supply them for a usable rate", missing)

    ke = rf + beta * erp

    kd_pre = inputs.pretax_cost_of_debt
    kd_after = kd_pre * (1.0 - marginal_tax_rate)

    wd = inputs.debt_weight
    we = 1.0 - wd

    wacc = we * ke + wd * kd_after

    return WACCResult(
        risk_free_rate=rf,
        beta=beta,
        equity_risk_premium=erp,
        cost_of_equity=ke,
        pretax_cost_of_debt=kd_pre,
        tax_rate=marginal_tax_rate,
        after_tax_cost_of_debt=kd_after,
        debt_weight=wd,
        equity_weight=we,
        wacc=wacc,
        missing_inputs=missing,
    )


def hamada_unlever_beta(levered_beta: float, debt_to_equity: float, tax_rate: float) -> float:
    """Unlevers beta using Hamada's formula: Beta_U = Beta_L / (1 + (1 - t) * (D / E))."""
    return levered_beta / (1.0 + (1.0 - tax_rate) * debt_to_equity)


def hamada_relever_beta(unlevered_beta: float, target_debt_to_equity: float, tax_rate: float) -> float:
    """Relevers beta using Hamada's formula: Beta_L = Beta_U * (1 + (1 - t) * (D / E))."""
    return unlevered_beta * (1.0 + (1.0 - tax_rate) * target_debt_to_equity)
