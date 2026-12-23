"""
financial_engine/valuation/bank_model.py — Bank valuation on reported accounts.

A bank is valued on its shareholders' equity: each year's profit is return on equity (ROE)
times opening equity, and what is not needed to grow equity can be paid out. Discounting those
payouts at the cost of equity equals book equity plus the present value of profit above the
cost of equity (residual income).

`build_bank_config` states that forecast as an ordinary engine configuration with no debt,
cash or working capital, so the engine's own DCF *is* the bank value. The website and every
download then read one number, and forecast equity still has to equal profit less payouts.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence

from financial_engine.core.fiscal_years import forecast_labels

BANK_VALUATION_MODEL = "bank_equity"
FORECAST_YEARS = 5
ROE_YEARS = 3
# Share of the gap between ROE and the cost of equity that lasts for good: none is the
# cautious end of the range, all of it the optimistic end.
GAP_KEPT_BASE, GAP_KEPT_LOW, GAP_KEPT_HIGH = 0.5, 0.0, 1.0
MAX_STARTING_GROWTH = 0.15
MAX_TAX_RATE = 0.50


class BankValueUndefined(ValueError):
    """The accounts are real, but the method gives no positive value from them."""


@dataclass(frozen=True)
class BankForecast:
    opening_equity: float
    average_roe: float
    roe: List[float]
    growth: List[float]
    profit: List[float]
    closing_equity: List[float]
    payout: List[float]


@dataclass(frozen=True)
class BankValueRange:
    low: float
    base: float
    high: float
    average_roe: float
    long_run_roe: float
    cost_of_equity: float
    price_to_book: float


def is_bank_model(config: Any) -> bool:
    return getattr(config.metadata, "valuation_model", "") == BANK_VALUATION_MODEL


def straight_line(start: float, end: float) -> List[float]:
    """A rate for each forecast year, moving in equal steps from this year's level to its long-run level."""
    step = (end - start) / (FORECAST_YEARS - 1)
    return [start + step * i for i in range(FORECAST_YEARS - 1)] + [end]


def average_roe(profit: Sequence[float], equity: Sequence[float]) -> float:
    """Mean return on average equity over the latest ROE_YEARS years."""
    years = range(max(1, len(equity) - ROE_YEARS), len(equity))
    returns = [profit[i] / ((equity[i] + equity[i - 1]) / 2.0) for i in years]
    return sum(returns) / len(returns)


def starting_growth(profit: Sequence[float], dividends: Sequence[float], equity: Sequence[float]) -> float:
    """Equity growth the bank has shown it can fund itself.

    The lower of growth in reported equity (which buybacks reduce) and the share of profit
    kept after dividends (which a merger or share issue does not inflate).
    """
    first = max(0, len(equity) - 1 - ROE_YEARS)
    span = len(equity) - 1 - first
    reported = (equity[-1] / equity[first]) ** (1.0 / span) - 1.0
    kept = [
        (profit[i] - dividends[i]) / ((equity[i] + equity[i - 1]) / 2.0)
        for i in range(first + 1, len(equity))
    ]
    return max(0.0, min(reported, sum(kept) / len(kept), MAX_STARTING_GROWTH))


def forecast_bank(
    profit: Sequence[float],
    dividends: Sequence[float],
    equity: Sequence[float],
    cost_of_equity: float,
    long_run_growth: float,
    gap_kept: float = GAP_KEPT_BASE,
) -> BankForecast:
    """ROE and equity growth move in a straight line to their long-run levels by year 5."""
    if len(equity) < 3 or min(equity) <= 0:
        raise BankValueUndefined("At least three years of positive shareholders' equity are required.")
    start = average_roe(profit, equity)
    if start <= 0:
        raise BankValueUndefined("The bank made no profit on average over the years used.")
    long_run = cost_of_equity + gap_kept * (start - cost_of_equity)
    if long_run <= long_run_growth:
        raise BankValueUndefined("Long-run return on equity does not cover long-run growth.")

    roe = straight_line(start, long_run)
    growth = [
        min(g, r) for g, r in zip(straight_line(starting_growth(profit, dividends, equity), long_run_growth), roe)
    ]
    opening, profits, closing = equity[-1], [], []
    for r, g in zip(roe, growth):
        profits.append(opening * r)
        opening *= 1.0 + g
        closing.append(opening)
    return BankForecast(
        opening_equity=equity[-1],
        average_roe=start,
        roe=roe,
        growth=growth,
        profit=profits,
        closing_equity=closing,
        payout=[1.0 - g / r for r, g in zip(roe, growth)],
    )


def residual_income_value(forecast: BankForecast, cost_of_equity: float, long_run_growth: float) -> float:
    """Equity value: book equity plus discounted profit above the cost of equity."""
    value, opening = forecast.opening_equity, forecast.opening_equity
    for year, (profit, closing) in enumerate(zip(forecast.profit, forecast.closing_equity), start=1):
        value += (profit - cost_of_equity * opening) / (1.0 + cost_of_equity) ** year
        opening = closing
    later = opening * (forecast.roe[-1] - cost_of_equity) / (cost_of_equity - long_run_growth)
    return value + later / (1.0 + cost_of_equity) ** FORECAST_YEARS


def _reported(hist: Any) -> tuple[List[float], List[float], List[float]]:
    """(profit, dividends, equity) from the engine's historical statements."""
    profit = [
        r - c - e - o - d - i - t
        for r, c, e, o, d, i, t in zip(hist.revenue, hist.cogs, hist.employee_costs, hist.other_expenses,
                                       hist.depreciation, hist.interest, hist.tax)
    ]
    equity = [s + r for s, r in zip(hist.share_capital, hist.retained_earnings)]
    return profit, list(hist.dividends), equity


def bank_forecast_of(model: Any, gap_kept: float = GAP_KEPT_BASE) -> BankForecast:
    """The forecast behind a solved bank model, or the same one with another ROE outcome."""
    dcf = model.dcf_result
    return forecast_bank(*_reported(model.config.historicals), dcf.wacc, dcf.terminal_growth_rate, gap_kept)


def bank_value_range(model: Any) -> BankValueRange:
    """Value per share if above-normal returns vanish, half remain (the model's value), or all last."""
    dcf = model.dcf_result
    ends = sorted(
        residual_income_value(bank_forecast_of(model, kept), dcf.wacc, dcf.terminal_growth_rate)
        / dcf.shares_outstanding
        for kept in (GAP_KEPT_LOW, GAP_KEPT_HIGH)
    )
    base = bank_forecast_of(model)
    return BankValueRange(
        low=ends[0],
        base=dcf.value_per_share,
        high=ends[1],
        average_roe=base.average_roe,
        long_run_roe=base.roe[-1],
        cost_of_equity=dcf.wacc,
        price_to_book=dcf.equity_value / base.opening_equity,
    )


def build_bank_config(
    company: Dict[str, Any], risk_free_rate: float, equity_risk_premium: float, long_run_growth: float,
    notes: Sequence[str] = (),
) -> Dict[str, Any]:
    """Engine configuration whose DCF equals the bank's equity value. `notes` say where the rates came from."""
    hist = company["historicals"]
    beta = float(company["beta"])
    cost_of_equity = risk_free_rate + beta * equity_risk_premium
    profit = hist["reported_net_income"]
    forecast = forecast_bank(profit, hist["dividends"], hist["total_equity"], cost_of_equity, long_run_growth)

    recent_tax, recent_profit = sum(hist["tax"][-ROE_YEARS:]), sum(profit[-ROE_YEARS:])
    tax_rate = min(MAX_TAX_RATE, max(0.0, recent_tax / (recent_profit + recent_tax)))
    income, costs, retained = hist["revenue"][-1], [], []
    opening = forecast.opening_equity
    for earned, growth, closing in zip(forecast.profit, forecast.growth, forecast.closing_equity):
        income *= 1.0 + growth
        costs.append(1.0 - earned / (1.0 - tax_rate) / income)
        retained.append((closing - opening) / income)
        opening = closing

    zeros = [0.0] * FORECAST_YEARS
    return {
        "metadata": {
            "name": company["name"],
            "ticker": company["ticker"].replace(".NS", ""),
            "industry": company["industry"],
            "currency": company["currency"],
            "currency_unit": company["currency_unit"],
            "shares_unit": company["shares_unit"],
            "historical_years": company["years"],
            "projection_years": forecast_labels(company["years"][-1], FORECAST_YEARS),
            "description": (
                f"{company.get('data_source') or 'Annual accounts and quote'} for {company['name']}. "
                "Assets are shown net of deposits and all other liabilities, so they equal shareholders' equity."
            ),
            "valuation_model": BANK_VALUATION_MODEL,
            "notes": list(notes),
        },
        "historicals": hist,
        "assumptions": {
            "revenue_growth": forecast.growth,
            "cogs_pct_revenue": zeros,
            "employee_pct_revenue": zeros,
            "other_opex_pct_revenue": costs,
            "receivable_days": zeros,
            "inventory_days": zeros,
            "payable_days": zeros,
            "capex_pct_revenue": retained,
            "depreciation_pct_opening_nb": zeros,
            "interest_rate": zeros,
            "debt_repayment": zeros,
            "tax_rate": [tax_rate] * FORECAST_YEARS,
            "dividend_payout": forecast.payout,
        },
        "valuation_inputs": {
            "risk_free_rate": risk_free_rate,
            "beta": beta,
            "equity_risk_premium": equity_risk_premium,
            "pretax_cost_of_debt": 0.0,
            "debt_weight": 0.0,
            "terminal_growth_rate": long_run_growth,
            "shares_outstanding": company["shares_outstanding"],
            "exit_multiple_ev_ebitda": 0.0,
            "current_market_price": company["current_market_price"],
        },
    }


def bank_summary(model: Any, bank_metrics: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """The bank section of a finished valuation, as the website and Word report read it."""
    values = bank_value_range(model)
    dcf = model.dcf_result
    return {
        "methodology": "Residual income on reported equity, with above-normal profits fading over five years",
        "cost_of_equity_pct": round(values.cost_of_equity * 100.0, 2),
        "implied_equity_value": round(float(dcf.equity_value), 2),
        "implied_pb": round(values.price_to_book, 2),
        "roe_pct": round(values.average_roe * 100.0, 2),
        "long_run_roe_pct": round(values.long_run_roe * 100.0, 2),
        "roe_ke_spread_bps": round((values.average_roe - values.cost_of_equity) * 10000.0, 1),
        "value_per_share": round(float(dcf.value_per_share), 2),
        "low_value_per_share": round(values.low, 2),
        "high_value_per_share": round(values.high, 2),
        "forecast_payouts": [round(float(x), 4) for x in dcf.fcff],
        "bank_metrics": dict(bank_metrics or {}),
    }
