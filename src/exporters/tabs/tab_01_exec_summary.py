"""
tab_01_exec_summary.py
Executive summary: the scenario switch, the issued values, and a live check against them.
"""
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter as col
from openpyxl.worksheet.datavalidation import DataValidation

from src.exporters.styles import ExcelStyles as S
from src.exporters.tabs.cells import put, safe_text
from src.exporters.tabs.tab_07_dcf import PRICE_CELL
from src.exporters.workbook_spec import DCF, INCOME, WorkbookSpec

SUMMARY = "01_Exec_Summary"
NAVY = "FF1F4E79"


def _choice(formulas) -> str:
    return f"=CHOOSE($B$2,{','.join(formulas)})"


def build_exec_summary(wb, engine_output: dict, metadata: dict, spec: WorkbookSpec):
    ws = wb.create_sheet(SUMMARY)
    name = metadata.get("name") or metadata.get("company_name") or "Company"
    ws["A1"].value, ws["A1"].font = safe_text(f"{name} — Executive Summary"), Font(bold=True, size=14)
    names = [s.name for s in spec.scenarios]
    ws["A2"].value = f"Scenario ({', '.join(f'{i}={n}' for i, n in enumerate(names, start=1))})"
    ws["A2"].font = Font(bold=True)
    ws["B2"].value, ws["B2"].font = 1, Font(color=S.BLUE, bold=True)
    rule = DataValidation(type="whole", operator="between", formula1="1", formula2=str(len(names)), showErrorMessage=True,
                          errorTitle="Invalid", error=f"Enter a whole number from 1 to {len(names)}")
    rule.add("B2")
    ws.add_data_validation(rule)
    ws["A3"].value = safe_text(f"Amounts in {metadata.get('currency', '')} {metadata.get('unit', '')}".strip())

    income = engine_output["Base"]["income_statement"]
    revenue, ebitda, profit = (list(income[k].values()) for k in ("revenue", "ebitda", "pat"))
    latest, final = col(spec.first_projected - 1), col(spec.last_column)
    ws.cell(4, 1, "KEY PERFORMANCE INDICATORS")
    for c, text in enumerate(("Metric", "Base case, as issued", "Live model, chosen scenario"), start=1):
        ws.cell(5, c, text).font = Font(bold=True)
    kpis = (
        ("Revenue (Last Historical)", float(revenue[len(spec.historical) - 1] or 0.0), f"{latest}5", S.currency_format),
        ("Revenue (Terminal Year)", revenue[-1], f"{final}5", S.currency_format),
        ("EBITDA Margin (Terminal Year)", ebitda[-1] / revenue[-1] if revenue[-1] else 0.0, f"{final}12", S.pct_format),
        ("Net Margin (Terminal Year)", profit[-1] / revenue[-1] if revenue[-1] else 0.0, f"{final}19", S.pct_format),
    )
    for row, (label, value, ref, fmt) in enumerate(kpis, start=6):
        ws.cell(row, 1, label)
        put(ws, row, 2, value, fmt)
        put(ws, row, 3, f"='{INCOME}'!{ref}", fmt)

    ws.cell(11, 1, "VALUATION BY SCENARIO")
    for c, text in enumerate(("As issued", "Enterprise Value", "Equity Value", "Value / Share"), start=1):
        ws.cell(12, c, text).font = Font(bold=True)
    for row, scenario in enumerate(names, start=13):
        dcf = engine_output[scenario].get("dcf") or engine_output[scenario]["dcf_results"]
        ws.cell(row, 1, scenario)
        for c, key in enumerate(("enterprise_value", "equity_value", "price_per_share"), start=2):
            put(ws, row, c, float(dcf[key]))
    ws.cell(17, 1, "Live model, chosen scenario").font = Font(bold=True)
    for c, ref in ((2, "B40"), (3, "B42"), (4, PRICE_CELL)):
        put(ws, 17, c, f"='{DCF}'!{ref}", bold=True)
    ws.cell(18, 1, "Live model less issued value")
    for c in (2, 3, 4):
        put(ws, 18, c, "=ROUND({0}17-{1},4)".format(col(c), _choice(f"{col(c)}{13 + i}" for i in range(len(names)))[1:]))
    ws.cell(20, 1, "The last line is zero until an input is changed. Blue figures are inputs; the rest are formulas.")

    for row in (4, 11):
        S.header_style(ws, row, NAVY)
        ws.cell(row, 1).font = Font(bold=True, color="FFFFFFFF")
        ws.cell(row, 1).alignment = Alignment(horizontal="left")
    for letter, width in zip("ABCD", (36, 24, 28, 20)):
        ws.column_dimensions[letter].width = width
    return ws
