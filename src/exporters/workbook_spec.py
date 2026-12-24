"""
workbook_spec.py — the inputs a company workbook is calculated from.

Two engines produce valuations: financial_engine (listed companies, a rate for every year) and
src.engine (uploaded and ERP accounts, one rate per scenario). This module turns either result into
the same yearly inputs, plus the few rules on which the engines differ, so that the workbook's
formulas give the value the engine issued.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Sequence, Tuple

ASSUMPTIONS, INCOME, BALANCE = "02_Assumptions", "03_Income_Statement", "04_Balance_Sheet"
CASH, SCHEDULES, DCF = "05_Cash_Flow", "06_Schedules", "07_DCF_&_Sensitivity"
FIRST_COLUMN = 2  # column B holds the first year on every statement sheet

# Yearly inputs: name -> (row of the active figure on 02_Assumptions, label, is a percentage)
YEARLY: Dict[str, Tuple[int, str, bool]] = {
    "growth": (5, "Revenue Growth %", True),
    "gross_margin": (6, "Gross Margin %", True),
    "employee": (8, "Employee Cost %", True),
    "opex": (9, "Other Opex %", True),
    "depreciation": (10, "Depreciation % of Opening Fixed Assets", True),
    "interest": (11, "Interest Rate %", True),
    "tax": (12, "Tax Rate %", True),
    "payout": (13, "Dividend Payout %", True),
    "receivable_days": (14, "Receivable Days", False),
    "inventory_days": (15, "Inventory Days", False),
    "payable_days": (16, "Payable Days", False),
    "capex": (17, "CapEx % of Revenue", True),
    "repayment": (18, "Debt Repayment", False),
}
EBITDA_MARGIN_ROW = 7
SINGLE_HEADER_ROW = 20
# Single inputs: name -> (row, label, is a percentage). The active figure is in column E.
SINGLE: Dict[str, Tuple[int, str, bool]] = {
    "risk_free": (21, "Risk-Free Rate", True),
    "erp": (22, "Equity Risk Premium", True),
    "beta": (23, "Beta", False),
    "cost_of_debt": (24, "Cost of Debt, Pre-tax", True),
    "debt_weight": (25, "Debt Weight", True),
    "terminal_growth": (26, "Terminal Growth Rate", True),
    "exit_multiple": (27, "Exit Multiple (EV/EBITDA)", False),
    "shares": (28, "Shares Outstanding", False),
    "set_rate": (29, "Discount Rate Set by Valuer (0 = use WACC)", True),
    "other_follow": (30, "Other Liabilities Grow With Revenue (1/0)", False),
}
SCENARIO_TOP, SCENARIO_HEIGHT = 32, len(YEARLY) + 2

BALANCE_ITEMS = ("cash", "receivables", "inventory", "net_fixed_assets", "other_assets", "payables", "debt",
                 "other_liabilities", "share_capital", "retained_earnings")
OPENING_ITEMS = ("revenue", *BALANCE_ITEMS)
AMOUNT_WIDTH = 15  # columns, in characters: enough for figures in lakhs, crores or millions


@dataclass(frozen=True)
class ScenarioInputs:
    name: str
    yearly: Mapping[str, Sequence[float]]
    single: Mapping[str, float]


@dataclass(frozen=True)
class WorkbookSpec:
    historical: Tuple[str, ...]
    notes: Tuple[str, ...]
    amount_width: int
    projected: Tuple[str, ...]
    scenarios: Tuple[ScenarioInputs, ...]
    opening: Mapping[str, float]  # the balances the forecast starts from
    interest_on_average_debt: bool
    tax_can_be_negative: bool
    dcf_uses_tax_paid: bool  # tax on EBIT at the year's tax / profit before tax, not the stated rate

    @property
    def periods(self) -> Tuple[str, ...]:
        return (*self.historical, *self.projected)

    @property
    def first_projected(self) -> int:
        return FIRST_COLUMN + len(self.historical)

    @property
    def last_column(self) -> int:
        return FIRST_COLUMN + len(self.periods) - 1


def _latest(series: Mapping[str, Any], years: Sequence[str]) -> float:
    """The last year with a figure, as the engine's forecast uses; none at all counts as zero."""
    values = [series.get(y) for y in years]
    return float(next((v for v in reversed(values) if v is not None), 0.0))


def amount_width(engine_output: Mapping[str, Any]) -> int:
    """Column width that shows every amount: Excel prints #### for a figure wider than its column.

    It leaves room for one more digit than the largest figure of the statements and valuations, for the sums worked out
    only in the workbook and for larger inputs typed in later."""
    scenarios = [s for s in engine_output.values() if isinstance(s, Mapping)]
    statements = [s.get(page) or {} for s in scenarios for page in ("income_statement", "balance_sheet")]
    by_year = [line for statement in statements for line in statement.values() if isinstance(line, Mapping)]
    figures = [f for line in (*by_year, *(s.get("dcf") or {} for s in scenarios)) for f in line.values()]
    largest = max((abs(f) for f in figures if isinstance(f, (int, float))), default=0.0)
    return max(AMOUNT_WIDTH, len(f"{largest * 10:,.2f}") + 1)


def _from_model(model: Any) -> Tuple[ScenarioInputs, ...]:
    from financial_engine.core.types import ScenarioType
    from financial_engine.simulation.scenarios import create_scenario_configurations

    configs, income = create_scenario_configurations(model.config), model.income_statement
    n_hist = len(model.config.metadata.historical_years)
    gross_margin = list(income.gross_margin[n_hist:])  # the same in every scenario
    result: List[ScenarioInputs] = []
    for name, kind in (("Base", ScenarioType.BASE), ("Bull", ScenarioType.BULL), ("Bear", ScenarioType.BEAR)):
        a, v = configs[kind].assumptions, configs[kind].valuation_inputs
        result.append(ScenarioInputs(name, {
            "growth": a.revenue_growth, "gross_margin": gross_margin, "employee": a.employee_pct_revenue,
            "opex": a.other_opex_pct_revenue, "depreciation": a.depreciation_pct_opening_nb,
            "interest": a.interest_rate, "tax": a.tax_rate, "payout": a.dividend_payout,
            "receivable_days": a.receivable_days, "inventory_days": a.inventory_days,
            "payable_days": a.payable_days, "capex": a.capex_pct_revenue, "repayment": a.debt_repayment,
        }, {
            # The rates the engine used, which may have come from its fallback for a missing input.
            "risk_free": model.dcf_result.wacc_details.risk_free_rate,
            "erp": model.dcf_result.wacc_details.equity_risk_premium,
            "beta": v.beta, "cost_of_debt": v.pretax_cost_of_debt, "debt_weight": v.debt_weight,
            "terminal_growth": v.terminal_growth_rate, "exit_multiple": v.exit_multiple_ev_ebitda,
            "shares": v.shares_outstanding, "set_rate": 0.0,
            "other_follow": float(a.other_liabilities_follow_revenue),
        }))
    return tuple(result)


def _from_drivers(engine_output: Mapping[str, Any], n_years: int) -> Tuple[ScenarioInputs, ...]:
    result: List[ScenarioInputs] = []
    for name in ("Base", "Bull", "Bear"):
        scenario = engine_output.get(name)
        if not scenario:
            continue
        d, v = scenario["drivers"], scenario["valuation_inputs"]
        yearly = {
            # This engine forecasts one operating-cost figure: gross margin less EBITDA margin.
            "growth": d.revenue_growth, "gross_margin": d.avg_gross_margin, "employee": 0.0,
            "opex": d.avg_gross_margin - d.avg_ebitda_margin, "depreciation": d.depreciation_rate,
            "interest": d.interest_rate, "tax": d.effective_tax_rate, "payout": d.dividend_payout,
            "receivable_days": d.dso_days, "inventory_days": d.dii_days, "payable_days": d.dpo_days,
            "capex": d.capex_intensity, "repayment": d.debt_repayment_annual,
        }
        result.append(ScenarioInputs(name, {k: [x] * n_years for k, x in yearly.items()}, {
            "risk_free": v["risk_free_rate"], "erp": v["equity_risk_premium"], "beta": v["beta"],
            "cost_of_debt": v["pretax_cost_of_debt"], "debt_weight": v["debt_weight"],
            "terminal_growth": v["terminal_growth_rate"], "exit_multiple": v["exit_multiple_ev_ebitda"],
            "shares": v["shares_outstanding"], "set_rate": v["discount_rate_set"], "other_follow": 0.0,
        }))
    return tuple(result)


def build_workbook_spec(engine_output: Mapping[str, Any]) -> WorkbookSpec:
    """Read the inputs from a compiled engine output (after `_prepare_output`)."""
    base, model = engine_output["Base"], engine_output.get("company_model")
    income, balance = base["income_statement"], base["balance_sheet"]
    projected = tuple(base["model_output"].periods)
    historical = tuple(list(income["revenue"])[: -len(projected)])
    reported = {**base.get("reported", {}), **({} if "reported" in base else {**balance, "revenue": income["revenue"]})}
    return WorkbookSpec(
        notes=tuple(base.get("model_notes") or ()),
        amount_width=amount_width(engine_output),
        historical=historical,
        projected=projected,
        scenarios=_from_model(model) if model is not None else _from_drivers(engine_output, len(projected)),
        opening={k: _latest(reported.get(k, {}), historical) for k in OPENING_ITEMS},
        interest_on_average_debt=model is not None,
        tax_can_be_negative=model is not None,
        dcf_uses_tax_paid=model is None,
    )
