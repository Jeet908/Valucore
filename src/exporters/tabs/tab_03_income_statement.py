"""
tab_03_income_statement.py
Income statement: reported years as given, forecast years as formulas.
"""
from openpyxl.utils import get_column_letter as col

from src.exporters.styles import ExcelStyles as S
from src.exporters.tabs.cells import given, put, put_reported, statement_sheet, yearly
from src.exporters.workbook_spec import FIRST_COLUMN, INCOME, SCHEDULES, WorkbookSpec

LABELS = {
    5: "Revenue", 6: "COGS", 7: "Gross Profit", 8: "Gross Margin %", 9: "Employee Costs", 10: "Other Opex",
    11: "EBITDA", 12: "EBITDA Margin %", 13: "D&A", 14: "EBIT", 15: "Interest", 16: "PBT", 17: "Tax", 18: "PAT",
    19: "Net Margin %",
}
_REPORTED = {5: "revenue", 6: "cogs", 7: "gross_profit", 9: "employee_costs", 11: "ebitda", 13: "depreciation",
             14: "ebit", 15: "interest", 16: "pbt", 17: "tax", 18: "pat"}
_MARGINS = {8: 7, 12: 11, 19: 18}


def build_income_statement(wb, engine_output: dict, spec: WorkbookSpec):
    income = engine_output["Base"]["income_statement"]
    ws = statement_sheet(wb, INCOME, "INCOME STATEMENT", spec, LABELS, bold_rows=(5, 7, 11, 14, 18))

    latest = spec.first_projected - 1
    for i, period in enumerate(spec.historical):
        c = FIRST_COLUMN + i
        for row, key in _REPORTED.items():
            put_reported(ws, row, c, income.get(key, {}).get(period),
                         start=spec.opening["revenue"] if (c, key) == (latest, "revenue") else None)
        if given(ws, c, 7, 11):
            # Everything between gross profit and EBITDA that is not shown as employee cost.
            put(ws, 10, c, f"={col(c)}7-{col(c)}9-{col(c)}11")

    tax_floor = "{0}" if spec.tax_can_be_negative else "MAX(0,{0})"
    for c in range(spec.first_projected, spec.last_column + 1):
        x, before = col(c), col(c - 1)
        formulas = {
            5: f"={before}5*(1+{yearly('growth', x)})",
            6: f"={x}5*(1-{yearly('gross_margin', x)})",
            7: f"={x}5-{x}6",
            9: f"={x}5*{yearly('employee', x)}",
            10: f"={x}5*{yearly('opex', x)}",
            11: f"={x}7-{x}9-{x}10",
            13: f"='{SCHEDULES}'!{x}15",
            14: f"={x}11-{x}13",
            15: f"='{SCHEDULES}'!{x}22",
            16: f"={x}14-{x}15",
            17: "=" + tax_floor.format(f"{x}16*{yearly('tax', x)}"),
            18: f"={x}16-{x}17",
        }
        for row, formula in formulas.items():
            put(ws, row, c, formula, bold=row in (7, 11, 14, 18))

    for c in range(FIRST_COLUMN, spec.last_column + 1):
        for row, source in _MARGINS.items():
            if given(ws, c, 5, source):
                put(ws, row, c, f"=IF({col(c)}5=0,0,{col(c)}{source}/{col(c)}5)", S.pct_format)
    return ws
