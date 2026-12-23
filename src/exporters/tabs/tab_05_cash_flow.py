"""
tab_05_cash_flow.py
Cash flow statement; closing cash feeds the balance sheet.
"""
from openpyxl.utils import get_column_letter as col

from src.exporters.tabs.cells import given, put, put_reported, statement_sheet, yearly
from src.exporters.tabs.tab_04_balance_sheet import add_zero_check
from src.exporters.workbook_spec import BALANCE, CASH, FIRST_COLUMN, INCOME, SCHEDULES, WorkbookSpec

LABELS = {
    5: "OPERATING ACTIVITIES", 6: "Net Income", 7: "Add: D&A", 8: "Change in Working Capital & Other Liabilities", 9: "CFO",
    11: "INVESTING ACTIVITIES", 12: "CapEx", 13: "CFI", 15: "FINANCING ACTIVITIES", 16: "Debt Repayment",
    17: "Dividends Paid", 18: "CFF", 20: "Net Change in Cash", 21: "Opening Cash", 22: "Ending Cash",
    24: "CASH BRIDGE CHECK",
}


def build_cash_flow(wb, engine_output: dict, spec: WorkbookSpec):
    cash_flow = engine_output["Base"]["cash_flow"]
    ws = statement_sheet(wb, CASH, "CASH FLOW STATEMENT", spec, LABELS, bold_rows=(5, 9, 11, 13, 15, 18, 20, 22, 24))

    for i, period in enumerate(spec.historical):
        c = FIRST_COLUMN + i
        for row, key, sign in ((9, "cfo", 1), (12, "capex", -1), (13, "cfi", 1), (18, "cff", 1)):
            reported = cash_flow[key].get(period)
            put_reported(ws, row, c, None if reported is None else sign * reported)
        if given(wb[BALANCE], c, 6):
            put(ws, 22, c, f"='{BALANCE}'!{col(c)}6", bold=True)

    for c in range(spec.first_projected, spec.last_column + 1):
        x, before = col(c), col(c - 1)
        formulas = {
            6: f"='{INCOME}'!{x}18", 7: f"='{INCOME}'!{x}13", 8: f"='{SCHEDULES}'!{x}11-'{SCHEDULES}'!{x}10", 9: f"=SUM({x}6:{x}8)",
            12: f"=-'{SCHEDULES}'!{x}14", 13: f"={x}12",
            16: f"=-'{SCHEDULES}'!{x}20", 17: f"=-'{INCOME}'!{x}18*{yearly('payout', x)}", 18: f"={x}16+{x}17",
            20: f"={x}9+{x}13+{x}18", 21: f"={before}22", 22: f"={x}21+{x}20",
        }
        for row, formula in formulas.items():
            put(ws, row, c, formula, bold=row in (9, 13, 18, 20, 22))

    for c in range(FIRST_COLUMN, spec.last_column + 1):
        if given(ws, c, 22):
            put(ws, 24, c, f"=ROUND({col(c)}22-'{BALANCE}'!{col(c)}6,4)", bold=True)
    add_zero_check(ws, 24, spec.last_column)
    return ws
