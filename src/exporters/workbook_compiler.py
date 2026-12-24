"""
workbook_compiler.py
WorkbookCompiler compiles an institutional-grade .xlsx model using openpyxl.
"""
import os
from typing import Any, Mapping

import openpyxl

from src.engine.history import complete_history, last_reported, numbers
from src.exporters.tabs.tab_01_exec_summary import build_exec_summary
from src.exporters.tabs.tab_02_assumptions import build_assumptions
from src.exporters.tabs.tab_03_income_statement import build_income_statement
from src.exporters.tabs.tab_04_balance_sheet import build_balance_sheet
from src.exporters.tabs.tab_05_cash_flow import build_cash_flow
from src.exporters.tabs.tab_06_schedules import build_schedules
from src.exporters.tabs.tab_07_dcf import build_dcf
from src.exporters.tabs.tab_08_raw_data import build_raw_data
from src.exporters.tabs.tab_09_audit_ledger import build_audit_ledger
from src.exporters.workbook_spec import OPENING_ITEMS, build_workbook_spec

# The lines of each statement, and where the model keeps their forecast.
INCOME_LINES = {
    "revenue": "is_revenue", "cogs": "is_cogs", "gross_profit": "is_gross_profit", "ebitda": "is_ebitda",
    "depreciation": "is_depreciation", "ebit": "is_ebit", "interest": "is_interest", "pbt": "is_pbt", "tax": "is_tax",
    "pat": "is_pat", "employee_costs": "is_employee_costs",
}
BALANCE_LINES = {
    "cash": "bs_cash", "receivables": "bs_receivables", "inventory": "bs_inventory", "net_fixed_assets": "bs_nfa",
    "other_assets": "bs_other_assets", "payables": "bs_payables", "debt": "bs_debt",
    "other_liabilities": "bs_other_liabilities", "share_capital": "bs_share_capital",
    "retained_earnings": "bs_retained_earnings",
}
CASH_FLOW_LINES = {"cfo": "cf_cfo", "cfi": "cf_cfi", "cff": "cf_cff", "capex": "cf_capex"}


def completed_accounts(normalized_financials: Any) -> dict:
    """A copy of the accounts with the lines they imply worked out; the raw data page lists them as given."""
    given = normalized_financials.model_dump() if hasattr(normalized_financials, "model_dump") else normalized_financials
    accounts = complete_history(given if isinstance(given, dict) else {})
    spending = [None if spent is None else abs(spent) for spent in accounts["capex"]]  # some files list it as an outflow
    return {**accounts, "periods": list(accounts.get("periods") or []), "capex": spending}


def _by_year(accounts: dict, model: Any, lines: Mapping[str, str]) -> dict:
    """{line: {year: figure}}. A figure the accounts leave blank is None: a zero would pass for a real one."""
    past = accounts["periods"]
    years = [*past, *getattr(model, "periods", [])]
    return {line: dict(zip(years, [*numbers(accounts.get(line), len(past)), *getattr(model, forecast, [])]))
            for line, forecast in lines.items()}


def _with_nil_balances(accounts: dict) -> dict:
    """A balance the accounts never show is nil, as in the valuation, in the years that have a balance sheet.

    One they do show in other years is a gap, and stays one."""
    balances = {line: numbers(accounts.get(line), len(accounts["periods"])) for line in BALANCE_LINES}
    nil = [0.0 if any(figure is not None for figure in year) else None for year in zip(*balances.values())]
    return {**accounts, **{line: nil for line, figures in balances.items() if last_reported(figures) is None}}


def _prepare_output(engine_output: dict, normalized_financials) -> dict:
    accounts = completed_accounts(normalized_financials)
    for s_data in engine_output.values():
        if not isinstance(s_data, dict):
            continue
        model = s_data.get("model_output")
        if not s_data.get("income_statement"):
            # As reported, gaps included: the forecast starts from the last year that has a figure.
            s_data["reported"] = {k: dict(zip(accounts["periods"], accounts.get(k) or [])) for k in OPENING_ITEMS}
            s_data["income_statement"] = _by_year(accounts, model, INCOME_LINES)
        if not s_data.get("balance_sheet"):
            s_data["balance_sheet"] = _by_year(_with_nil_balances(accounts), model, BALANCE_LINES)
        if not s_data.get("cash_flow"):
            s_data["cash_flow"] = _by_year(accounts, model, CASH_FLOW_LINES)

        if not s_data.get("dcf"):
            dcf_res = s_data.get("dcf_results") or {}
            dcf_dict = dict(dcf_res) if isinstance(dcf_res, dict) else {}
            dcf_dict["wacc"] = s_data.get("wacc", 0.10)
            dcf_dict["terminal_value"] = s_data.get("terminal_value", 0.0)
            s_data["dcf"] = dcf_dict

    return engine_output


class WorkbookCompiler:
    def __init__(self):
        pass

    def compile(self, engine_output: dict, normalized_financials, metadata: dict, output_path: str) -> str:
        """
        Compiles the nine-sheet workbook. Its formulas reproduce the value the engine issued.
        
        engine_output: dict keyed by scenario (e.g. Base, Bull, Bear)
        normalized_financials: NormalizedFinancials model or dict
        metadata: company metadata dict
        output_path: path to save .xlsx
        
        Returns output_path
        """
        wb = openpyxl.Workbook()
        # Remove default sheet
        default_sheet = wb.active

        # Ensure engine_output has all expected structures
        engine_output = _prepare_output(engine_output, normalized_financials)
        
        spec = build_workbook_spec(engine_output)

        # Build tabs in order
        build_exec_summary(wb, engine_output, metadata or {}, spec)
        build_assumptions(wb, spec)
        build_income_statement(wb, engine_output, spec)
        build_balance_sheet(wb, engine_output, spec)
        build_cash_flow(wb, engine_output, spec)
        build_schedules(wb, spec)
        build_dcf(wb, spec)
        build_raw_data(wb, normalized_financials, spec.amount_width)
        build_audit_ledger(wb, engine_output, normalized_financials, metadata or {})

        # Remove the initial default sheet
        if default_sheet in wb.worksheets:
            wb.remove(default_sheet)

        # Freeze panes on row 2, column B for all sheets (cell B2)
        for ws in wb.worksheets:
            ws.freeze_panes = "B2"

        # Ensure output directory exists
        out_dir = os.path.dirname(os.path.abspath(output_path))
        if out_dir and not os.path.exists(out_dir):
            os.makedirs(out_dir, exist_ok=True)

        wb.calculation.fullCalcOnLoad = True
        wb.save(output_path)
        return output_path
