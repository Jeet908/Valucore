"""
tab_04_balance_sheet.py
Balance sheet with a balance check for every year.
"""
from openpyxl.comments import Comment
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import PatternFill
from openpyxl.utils import get_column_letter as col

from src.exporters.styles import ExcelStyles as S
from src.exporters.tabs.cells import put, single, statement_sheet, yearly
from src.exporters.workbook_spec import BALANCE, CASH, FIRST_COLUMN, INCOME, SCHEDULES, WorkbookSpec

LABELS = {
    5: "ASSETS", 6: "Cash", 7: "Receivables", 8: "Inventory", 9: "Net Fixed Assets", 10: "Other Assets",
    11: "TOTAL ASSETS", 13: "LIABILITIES & EQUITY", 14: "Payables", 15: "Debt", 16: "Other Liabilities",
    17: "Share Capital", 18: "Retained Earnings", 19: "TOTAL EQUITY", 20: "TOTAL LIAB+EQUITY", 21: "BALANCE CHECK",
}
_REPORTED = {6: "cash", 7: "receivables", 8: "inventory", 9: "net_fixed_assets", 10: "other_assets", 14: "payables",
             15: "debt", 16: "other_liabilities", 17: "share_capital", 18: "retained_earnings"}


def add_zero_check(ws, row: int, last_column: int) -> None:
    """Green when the check is zero, red when it is not."""
    cells = f"{col(FIRST_COLUMN)}{row}:{col(last_column)}{row}"
    for operator, colour in (("equal", S.GREEN_FILL), ("notEqual", S.RED_FILL)):
        fill = PatternFill(fill_type="solid", fgColor=colour, bgColor=colour)
        ws.conditional_formatting.add(cells, CellIsRule(operator=operator, formula=["0"], fill=fill))


def build_balance_sheet(wb, engine_output: dict, spec: WorkbookSpec):
    balance = engine_output["Base"]["balance_sheet"]
    ws = statement_sheet(wb, BALANCE, "BALANCE SHEET", spec, LABELS, bold_rows=(5, 11, 13, 19, 20, 21))

    latest = spec.first_projected - 1
    for i, period in enumerate(spec.historical):
        c = FIRST_COLUMN + i
        for row, key in _REPORTED.items():
            value = float(balance.get(key, {}).get(period) or 0.0)
            if c == latest and value != spec.opening[key]:
                value = spec.opening[key]
                ws.cell(row, c).comment = Comment("Not reported for this year. The last reported figure is used, "
                                                  "as in the valuation.", "ValuCore")
            put(ws, row, c, value)

    for c in range(spec.first_projected, spec.last_column + 1):
        x, before = col(c), col(c - 1)
        profit = f"'{INCOME}'!{x}18"
        formulas = {
            6: f"='{CASH}'!{x}22", 7: f"='{SCHEDULES}'!{x}6", 8: f"='{SCHEDULES}'!{x}7", 9: f"='{SCHEDULES}'!{x}16",
            10: f"={before}10", 14: f"='{SCHEDULES}'!{x}8", 15: f"='{SCHEDULES}'!{x}21",
            16: f"={before}16*(1+{yearly('growth', x)}*{single('other_follow')})",
            17: f"={before}17", 18: f"={before}18+{profit}-{profit}*{yearly('payout', x)}",
        }
        for row, formula in formulas.items():
            put(ws, row, c, formula)

    for c in range(FIRST_COLUMN, spec.last_column + 1):
        x = col(c)
        put(ws, 11, c, f"=SUM({x}6:{x}10)", bold=True)
        put(ws, 19, c, f"=SUM({x}17:{x}18)", bold=True)
        put(ws, 20, c, f"=SUM({x}14:{x}16)+{x}19", bold=True)
        put(ws, 21, c, f"=ROUND({x}11-{x}20,4)", bold=True)
    add_zero_check(ws, 21, spec.last_column)
    return ws
