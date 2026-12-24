"""
tab_02_assumptions.py
Every input of the forecast and valuation, by year and by scenario.
"""
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter as col

from src.exporters.styles import ExcelStyles as S
from src.exporters.tabs.cells import put, safe_text, statement_sheet
from src.exporters.workbook_spec import (
    ASSUMPTIONS, EBITDA_MARGIN_ROW, SCENARIO_HEIGHT, SCENARIO_TOP, SINGLE, SINGLE_HEADER_ROW, YEARLY, WorkbookSpec,
)


def build_assumptions(wb, spec: WorkbookSpec):
    labels = {row: label for row, label, _ in (*YEARLY.values(), *SINGLE.values())}
    ws = statement_sheet(wb, ASSUMPTIONS, "ASSUMPTIONS & DRIVERS", spec, {**labels, EBITDA_MARGIN_ROW: "EBITDA Margin %"})
    ws["A2"].value, ws["A2"].font = "Active Scenario (chosen on 01_Exec_Summary)", Font(bold=True)
    ws["B2"].value, ws["B2"].font = "='01_Exec_Summary'!B2", Font(color=S.GREEN, bold=True)
    ws.cell(4, 1, "FIGURES IN USE").font = Font(bold=True)

    offsets = [SCENARIO_TOP + i * SCENARIO_HEIGHT for i in range(len(spec.scenarios))]
    for top, scenario in zip(offsets, spec.scenarios):
        ws.cell(top, 1, f"{scenario.name.upper()} CASE INPUTS").font = Font(bold=True)
        for k, (name, (_, label, is_pct)) in enumerate(YEARLY.items(), start=1):
            ws.cell(top + k, 1, label)
            for i, value in enumerate(scenario.yearly[name]):
                put(ws, top + k, spec.first_projected + i, float(value), S.pct_format if is_pct else S.currency_format)

    for c in range(spec.first_projected, spec.last_column + 1):
        for k, (row, _, is_pct) in enumerate(YEARLY.values(), start=1):
            choices = ",".join(f"{col(c)}{top + k}" for top in offsets)
            put(ws, row, c, f"=CHOOSE($B$2,{choices})", S.pct_format if is_pct else S.currency_format)
        margin = "{0}{1}-{0}{2}-{0}{3}".format(
            col(c), YEARLY["gross_margin"][0], YEARLY["employee"][0], YEARLY["opex"][0])
        put(ws, EBITDA_MARGIN_ROW, c, f"={margin}", S.pct_format)

    headers = ["VALUATION INPUTS", *(s.name for s in spec.scenarios)]
    for c, text in [*enumerate(headers, start=1), (5, "In use")]:
        cell = ws.cell(SINGLE_HEADER_ROW, c, text)
        cell.font, cell.alignment = Font(bold=True), Alignment(horizontal="left" if c == 1 else "center")
    for name, (row, _, is_pct) in SINGLE.items():
        fmt = S.pct_format if is_pct else ("#,##0.0000" if name in ("beta", "shares") else S.currency_format)
        for i, scenario in enumerate(spec.scenarios):
            put(ws, row, 2 + i, float(scenario.single[name]), fmt)
        cells = ",".join(f"{col(2 + i)}{row}" for i in range(len(spec.scenarios)))
        put(ws, row, 5, f"=CHOOSE($B$2,{cells})", fmt)
    if spec.notes:
        top = ws.max_row + 2
        ws.cell(top, 1, "SOURCES AND ASSUMPTIONS").font = Font(bold=True)
        for i, note in enumerate(spec.notes, start=1):
            ws.cell(top + i, 1, safe_text(note))
    for c in range(2, 6):
        ws.column_dimensions[col(c)].width = max(16, spec.amount_width)
    return ws
