"""
tab_06_schedules.py
Working capital, fixed asset and debt schedules.
"""
from openpyxl.utils import get_column_letter as col

from src.exporters.tabs.cells import put, statement_sheet, yearly
from src.exporters.workbook_spec import BALANCE, FIRST_COLUMN, INCOME, SCHEDULES, WorkbookSpec

LABELS = {
    4: "WORKING CAPITAL SCHEDULE", 6: "Receivables", 7: "Inventory", 8: "Payables", 9: "NWC", 10: "ΔNWC",
    11: "Growth in Other Liabilities",
    12: "FIXED ASSET SCHEDULE", 13: "Opening NB", 14: "CapEx", 15: "Depreciation", 16: "Closing NB",
    18: "DEBT SCHEDULE", 19: "Opening Debt", 20: "Repayment", 21: "Closing Debt", 22: "Interest Expense",
}


def build_schedules(wb, spec: WorkbookSpec):
    ws = statement_sheet(wb, SCHEDULES, "SUPPORTING SCHEDULES", spec, LABELS, bold_rows=(4, 12, 18))

    # Reported years: closing balances only, taken from the balance sheet.
    for c in range(FIRST_COLUMN, spec.first_projected):
        for row, source in ((6, 7), (7, 8), (8, 14), (16, 9), (21, 15)):
            put(ws, row, c, f"='{BALANCE}'!{col(c)}{source}")

    for c in range(spec.first_projected, spec.last_column + 1):
        x, before = col(c), col(c - 1)
        revenue, cogs = f"'{INCOME}'!{x}5", f"'{INCOME}'!{x}6"
        repayment = yearly("repayment", x)
        interest_base = f"AVERAGE({x}19,{x}21)" if spec.interest_on_average_debt else f"{x}19"
        formulas = {
            6: f"={revenue}/365*{yearly('receivable_days', x)}",
            7: f"={cogs}/365*{yearly('inventory_days', x)}",
            8: f"={cogs}/365*{yearly('payable_days', x)}",
            11: f"='{BALANCE}'!{x}16-'{BALANCE}'!{before}16",
            13: f"={before}16",
            14: f"={revenue}*{yearly('capex', x)}",
            15: f"={x}13*{yearly('depreciation', x)}",
            16: f"={x}13+{x}14-{x}15",
            19: f"={before}21",
            20: f"={repayment}" if spec.interest_on_average_debt else f"=MIN({x}19,MAX(0,{repayment}))",
            21: f"=MAX(0,{x}19-{x}20)",
            22: f"={interest_base}*{yearly('interest', x)}",
        }
        for row, formula in formulas.items():
            put(ws, row, c, formula)

    for c in range(FIRST_COLUMN, spec.last_column + 1):
        x = col(c)
        put(ws, 9, c, f"={x}6+{x}7-{x}8")
        if c > FIRST_COLUMN:
            put(ws, 10, c, f"={x}9-{col(c - 1)}9")
    return ws
