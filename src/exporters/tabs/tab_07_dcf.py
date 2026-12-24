"""
tab_07_dcf.py
Discount rate, free cash flow, value per share and its sensitivity.
"""
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter as col

from financial_engine.valuation.terminal import MIN_RATE_GAP, too_close_in_excel
from src.exporters.styles import ExcelStyles as S
from src.exporters.tabs.cells import put, safe_text, single, yearly
from src.exporters.workbook_spec import BALANCE, DCF, INCOME, SCHEDULES, WorkbookSpec

PRICE_CELL = "B44"
WACC_STEPS, GROWTH_STEPS = (-0.02, -0.01, 0.0, 0.01, 0.02), (-0.01, -0.005, 0.0, 0.005, 0.01)


def _heading(ws, row: int, text: str) -> None:
    ws.cell(row, 1, text).font = Font(bold=True, size=11)


def _discount_rate(ws, last: str) -> None:
    _heading(ws, 3, "WACC CALCULATION")
    rows = (
        ("Risk-Free Rate", f"={single('risk_free')}", S.pct_format),
        ("Equity Risk Premium", f"={single('erp')}", S.pct_format),
        ("Beta", f"={single('beta')}", "0.0000"),
        ("Cost of Equity (Ke)", "=B4+B5*B6", S.pct_format),
        ("Cost of Debt (Kd)", f"={single('cost_of_debt')}", S.pct_format),
        ("Tax Rate", f"={yearly('tax', last)}", S.pct_format),
        ("After-tax Kd", "=B8*(1-B9)", S.pct_format),
        ("Equity Weight", "=1-B12", S.pct_format),
        ("Debt Weight", f"={single('debt_weight')}", S.pct_format),
        ("Discount Rate (WACC)", f"=IF({single('set_rate')}>0,{single('set_rate')},B7*B11+B10*B12)", S.pct_format),
    )
    for row, (label, formula, fmt) in enumerate(rows, start=4):
        ws.cell(row, 1, label)
        put(ws, row, 2, formula, fmt, bold=row == 13)


def _tax_rate(spec: WorkbookSpec, year: str) -> str:
    profit, tax = f"'{INCOME}'!{year}16", f"'{INCOME}'!{year}17"
    return f"IF({profit}=0,0.25,{tax}/{profit})" if spec.dcf_uses_tax_paid else "$B$9"


def _cash_flows(ws, spec: WorkbookSpec) -> str:
    """Free cash flow for each forecast year; returns the last year's column."""
    _heading(ws, 16, "UFCF TABLE")
    for row, label in enumerate(("EBIT", "Tax on EBIT", "NOPAT", "Add: D&A", "Less: CapEx", "Less: ΔNWC, net of Other Liabilities", "UFCF",
                                 "Discount Factor", "PV of UFCF"), start=18):
        ws.cell(row, 1, label)
    for i, period in enumerate(spec.projected):
        c, source = 2 + i, col(spec.first_projected + i)
        x = col(c)
        ws.cell(17, c, safe_text(period)).font = Font(bold=True)
        formulas = {
            18: f"='{INCOME}'!{source}14", 19: f"={x}18*{_tax_rate(spec, source)}", 20: f"={x}18-{x}19", 21: f"='{INCOME}'!{source}13",
            22: f"='{SCHEDULES}'!{source}14", 23: f"='{SCHEDULES}'!{source}10-'{SCHEDULES}'!{source}11",
            24: f"={x}20+{x}21-{x}22-{x}23",
            25: f"=1/(1+$B$13)^{i + 1}", 26: f"={x}24*{x}25",
        }
        for row, formula in formulas.items():
            put(ws, row, c, formula, "0.0000" if row == 25 else S.currency_format, bold=row == 24)
    return col(1 + len(spec.projected))


def _value(ws, spec: WorkbookSpec, last: str) -> None:
    latest, final = col(spec.first_projected - 1), col(spec.last_column)
    kept = f"(1-{_tax_rate(spec, final)})"
    fixed_assets, wear = f"'{SCHEDULES}'!{final}16", yearly("depreciation", final)
    working_capital = f"('{SCHEDULES}'!{final}9-'{BALANCE}'!{final}16*{single('other_follow')})"
    _heading(ws, 28, "TERMINAL VALUE")
    _heading(ws, 37, "ENTERPRISE & EQUITY VALUE")
    rows = (
        (29, "Terminal Growth Rate (g)", f"={single('terminal_growth')}", S.pct_format),
        (30, "Next Year UFCF if Growth Stopped (CapEx = D&A)", f"=(B35-{fixed_assets}*{wear})*{kept}", S.currency_format),
        (31, "Added per 100% Growth, less Assets Needed", f"=B35*{kept}-{fixed_assets}-{working_capital}", S.currency_format),
        (32, "Next Year UFCF (all growing at g)", "=B30+B31*B29", S.currency_format),
        (33, "TV — Gordon Growth (used)", f"=B32/IF(B13<=B29,{MIN_RATE_GAP},B13-B29)", S.currency_format),
        (34, "Exit Multiple (EV/EBITDA)", f"={single('exit_multiple')}", '0.0"x"'),
        (35, "Last Year EBITDA", f"='{INCOME}'!{final}11", S.currency_format),
        (36, "TV — Exit Multiple (for comparison)", "=B34*B35", S.currency_format),
        (38, "Sum of PV of FCFs", f"=SUM(B26:{last}26)", S.currency_format),
        (39, "PV of Terminal Value", f"=B33*{last}25", S.currency_format),
        (40, "Enterprise Value (EV)", "=B38+B39", S.currency_format),
        (41, "Less: Net Debt (latest balance sheet)", f"='{BALANCE}'!{latest}15-'{BALANCE}'!{latest}6", S.currency_format),
        (42, "Equity Value", "=B40-B41", S.currency_format),
        (43, "Shares Outstanding", f"={single('shares')}", "#,##0.0000"),
        (44, "Price Per Share", "=B42/B43", S.currency_format),
    )
    for row, label, formula, fmt in rows:
        ws.cell(row, 1, label)
        put(ws, row, 2, formula, fmt, bold=row in (40, 42, 44))


def _sensitivity(ws, last: str, n_years: int) -> None:
    _heading(ws, 46, "SENSITIVITY: Value per share, discount rate (down) × terminal growth (across)")
    for c, step in enumerate(GROWTH_STEPS, start=2):
        put(ws, 47, c, f"=$B$29+({step})", S.pct_format, bold=True)
        ws.cell(47, c).alignment = Alignment(horizontal="center")
    for row, step in enumerate(WACC_STEPS, start=48):
        put(ws, row, 1, f"=$B$13+({step})", S.pct_format, bold=True)
        for c in range(2, 2 + len(GROWTH_STEPS)):
            x = col(c)
            put(ws, row, c, f'=IF({too_close_in_excel(f"$A{row}", f"{x}$47", "$B$13", "$B$29")},"n/a",'
                            f"(NPV($A{row},$B$24:${last}$24)+($B$30+$B$31*{x}$47)"
                            f"/($A{row}-{x}$47)/(1+$A{row})^{n_years}-$B$41)/$B$43)")


def build_dcf(wb, spec: WorkbookSpec):
    ws = wb.create_sheet(DCF)
    ws["A1"].value, ws["A1"].font = "DCF VALUATION & SENSITIVITY ANALYSIS", Font(bold=True, size=14)
    _discount_rate(ws, col(spec.last_column))
    last = _cash_flows(ws, spec)
    _value(ws, spec, last)
    _sensitivity(ws, last, len(spec.projected))
    ws.column_dimensions["A"].width = 48
    for c in range(2, 12):
        ws.column_dimensions[col(c)].width = max(16, spec.amount_width)
    return ws
