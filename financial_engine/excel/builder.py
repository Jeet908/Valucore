"""
Institutional Excel Workbook Builder.
Constructs multi-tab, fully formula-driven financial models conforming to FAST/IB standards.
"""

from typing import Optional, Dict, Any, List
from pathlib import Path

try:
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.formatting.rule import ColorScaleRule
    from openpyxl.utils import get_column_letter
    OPENPYXL_AVAILABLE = True
except ImportError:
    OPENPYXL_AVAILABLE = False

from financial_engine.core.accounting import CHECK_TOLERANCE, difference_text
from financial_engine.core.config import ModelConfiguration
from financial_engine.audit.provenance import build_provenance_ledger
from financial_engine.excel.styles import (
    COLOR_NAVY_HEADER,
    COLOR_HEADER_TEXT,
    COLOR_SUBHEADER_FILL,
    FONT_BLUE_INPUT,
    FONT_BLACK_FORMULA,
    FONT_GREEN_LINK,
    FONT_RED_ALERT,
    FILL_LIGHT_YELLOW,
    FILL_LIGHT_GREEN,
    FILL_LIGHT_GREY,
    FORMAT_AMOUNT,
    FORMAT_PERCENT,
    FORMAT_DAYS,
    FORMAT_DISCOUNT_FACTOR,
    FORMAT_SHARE_PRICE,
)
from financial_engine.valuation.terminal import too_close_in_excel


class InstitutionalExcelBuilder:
    """Builds a complete, institutional, formula-driven Excel model."""

    def __init__(self, config: Optional[ModelConfiguration] = None, model: Any = None):
        self.config = model.config if model is not None else (config or ModelConfiguration())
        self.model = model

    def _solved_model(self) -> Any:
        """The solved model whose figures the audit sheet records."""
        if self.model is None:
            from financial_engine.engine import FinancialEngine

            self.model = FinancialEngine(self.config).solve(run_mc=False, run_scenarios=False)
        return self.model

    def build_workbook(self, output_path: str) -> str:
        """Constructs and saves the complete Excel workbook."""
        if not OPENPYXL_AVAILABLE:
            raise RuntimeError("openpyxl is required to generate .xlsx workbooks.")

        meta, hist = self.config.metadata, self.config.historicals
        assumed, rates = self.config.assumptions, self.config.valuation_inputs
        years = [*meta.historical_years, *meta.projection_years]
        n_hist = len(meta.historical_years)
        all_cols = [get_column_letter(3 + i) for i in range(len(years))]
        hist_cols, proj_cols = all_cols[:n_hist], all_cols[n_hist:]
        # Last reported year, first and last forecast years.
        base, first, last = hist_cols[-1], proj_cols[0], proj_cols[-1]
        currency, title = meta.currency.value, f"{meta.name} ({meta.ticker})"

        wb = openpyxl.Workbook()
        # Remove default sheet
        wb.remove(wb.active)

        # Style objects
        font_title = Font(name="Calibri", size=14, bold=True, color="002060")
        font_section = Font(name="Calibri", size=11, bold=True, color="000000")
        font_header = Font(name="Calibri", size=11, bold=True, color=COLOR_HEADER_TEXT)
        font_hardcode = Font(name="Calibri", size=11, bold=False, color=FONT_BLUE_INPUT)
        font_formula = Font(name="Calibri", size=11, bold=False, color=FONT_BLACK_FORMULA)
        font_total = Font(name="Calibri", size=11, bold=True, color=FONT_BLACK_FORMULA)
        font_link = Font(name="Calibri", size=11, bold=False, color=FONT_GREEN_LINK)

        fill_header = PatternFill(start_color=COLOR_NAVY_HEADER, end_color=COLOR_NAVY_HEADER, fill_type="solid")
        fill_subheader = PatternFill(start_color=COLOR_SUBHEADER_FILL, end_color=COLOR_SUBHEADER_FILL, fill_type="solid")
        fill_total = PatternFill(start_color="F2F2F2", end_color="F2F2F2", fill_type="solid")

        border_thin = Side(style="thin", color="D9D9D9")
        border_cell = Border(left=border_thin, right=border_thin, top=border_thin, bottom=border_thin)
        border_total = Border(
            top=Side(style="thin", color="000000"),
            bottom=Side(style="double", color="000000")
        )

        align_left = Alignment(horizontal="left", vertical="center")
        align_right = Alignment(horizontal="right", vertical="center")
        align_center = Alignment(horizontal="center", vertical="center")

        def _setup_sheet(ws, title, subtitle=meta.currency_unit):
            ws.views.sheetView[0].showGridLines = True
            ws["B1"] = title
            ws["B1"].font = font_title
            ws["B2"] = subtitle
            ws["B2"].font = Font(name="Calibri", size=10, italic=True, color="595959")
            
            # Row 3 year headers
            for col_letter, yr in zip(all_cols, years):
                cell = ws[f"{col_letter}3"]
                cell.value = yr
                cell.font = font_header
                cell.fill = fill_header
                cell.alignment = align_center

        # ==========================================
        # 1. Overview Sheet
        # ==========================================
        ws_map = wb.create_sheet(title="Overview")
        ws_map["B2"] = f"{title}: financial model"
        ws_map["B2"].font = font_title
        ws_map["B4"] = meta.description
        overview = (
            (6, f"Value per share ({currency})", "=DCF!C37", FORMAT_SHARE_PRICE),
            (7, f"Enterprise value ({meta.currency_unit})", "=DCF!C32", FORMAT_AMOUNT),
            (8, f"Equity value ({meta.currency_unit})", "=DCF!C35", FORMAT_AMOUNT),
            (9, "Discount rate (WACC)", "=DCF!C16", FORMAT_PERCENT),
            (10, "Balance sheet balances every year", "=Checks!C5", "General"),
        )
        for row, label, formula, fmt in overview:
            ws_map[f"B{row}"] = label
            ws_map[f"C{row}"] = formula
            ws_map[f"C{row}"].font, ws_map[f"C{row}"].number_format = font_total, fmt
            ws_map[f"C{row}"].alignment = align_right
        ws_map["B12"] = "Blue figures on the Inputs sheet are inputs. Everything else is a formula."

        # ==========================================
        # 2. Inputs Sheet
        # ==========================================
        ws_in = wb.create_sheet(title="Inputs")
        _setup_sheet(ws_in, f"{title} - Model Inputs")

        # Historical IS Inputs
        ws_in["B4"] = "[Historical income statement]"
        ws_in["B4"].font = font_section
        is_items = [
            (5, "Revenue", hist.revenue, FORMAT_AMOUNT),
            (6, "Cost of goods sold (COGS)", hist.cogs, FORMAT_AMOUNT),
            (8, "Employee costs", hist.employee_costs, FORMAT_AMOUNT),
            (9, "Other expenses", hist.other_expenses, FORMAT_AMOUNT),
            (11, "Depreciation", hist.depreciation, FORMAT_AMOUNT),
            (13, "Interest", hist.interest, FORMAT_AMOUNT),
            (15, "Tax", hist.tax, FORMAT_AMOUNT),
            (17, "Dividends paid", hist.dividends, FORMAT_AMOUNT),
        ]
        for row, label, vals, fmt in is_items:
            ws_in[f"B{row}"] = label
            ws_in[f"B{row}"].font = font_formula
            for i, val in enumerate(vals):
                col = hist_cols[i]
                c = ws_in[f"{col}{row}"]
                c.value = val
                c.font = font_hardcode
                c.number_format = fmt
                c.alignment = align_right

        # Historical BS Inputs
        ws_in["B19"] = "[Historical balance sheet]"
        ws_in["B19"].font = font_section
        bs_items = [
            (20, "Goodwill, investments and other assets", hist.other_assets, FORMAT_AMOUNT),
            (21, "Cash", hist.cash, FORMAT_AMOUNT),
            (22, "Receivables", hist.receivables, FORMAT_AMOUNT),
            (23, "Inventory", hist.inventory, FORMAT_AMOUNT),
            (24, "Net fixed assets (net block)", hist.net_fixed_assets, FORMAT_AMOUNT),
            (25, "Other liabilities (not payables or debt)", hist.other_liabilities, FORMAT_AMOUNT),
            (26, "Payables", hist.payables, FORMAT_AMOUNT),
            (27, "Debt", hist.debt, FORMAT_AMOUNT),
            (28, "Share capital", hist.share_capital, FORMAT_AMOUNT),
            (29, "Retained earnings", hist.retained_earnings, FORMAT_AMOUNT),
        ]
        for row, label, vals, fmt in bs_items:
            ws_in[f"B{row}"] = label
            ws_in[f"B{row}"].font = font_formula
            for i, val in enumerate(vals):
                col = hist_cols[i]
                c = ws_in[f"{col}{row}"]
                c.value = val
                c.font = font_hardcode
                c.number_format = fmt
                c.alignment = align_right

        # Projection Assumptions
        ws_in["B31"] = "[Projection assumptions]"
        ws_in["B31"].font = font_section
        assump_items = [
            (32, "Revenue growth", assumed.revenue_growth, FORMAT_PERCENT, True),
            (33, "COGS % revenue", assumed.cogs_pct_revenue, FORMAT_PERCENT, True),
            (34, "Employee costs % revenue", assumed.employee_pct_revenue, FORMAT_PERCENT, True),
            (35, "Other expenses % revenue", assumed.other_opex_pct_revenue, FORMAT_PERCENT, True),
            (36, "Receivable days", assumed.receivable_days, FORMAT_DAYS, True),
            (37, "Inventory days (on COGS)", assumed.inventory_days, FORMAT_DAYS, True),
            (38, "Payable days (on COGS)", assumed.payable_days, FORMAT_DAYS, True),
            (39, "Capex % revenue", assumed.capex_pct_revenue, FORMAT_PERCENT, True),
            (40, "Depreciation % opening net block", assumed.depreciation_pct_opening_nb, FORMAT_PERCENT, True),
            (41, "Interest rate on debt", assumed.interest_rate, FORMAT_PERCENT, True),
            (42, "Debt repayment", assumed.debt_repayment, FORMAT_AMOUNT, True),
            (43, "Tax rate", assumed.tax_rate, FORMAT_PERCENT, True),
            (44, "Dividend payout", assumed.dividend_payout, FORMAT_PERCENT, True),
        ]
        for row, label, vals, fmt, is_hc in assump_items:
            ws_in[f"B{row}"] = label
            ws_in[f"B{row}"].font = font_formula
            if row == 33 and vals is None:
                # Formula based COGS
                for col in proj_cols:
                    c = ws_in[f"{col}33"]
                    c.value = f"=1-AVERAGE(IS!C20:{base}20)" if col == first else f"={first}33"
                    c.font = font_formula
                    c.number_format = fmt
                    c.alignment = align_right
            else:
                for i, val in enumerate(vals):
                    col = proj_cols[i]
                    c = ws_in[f"{col}{row}"]
                    c.value = val
                    c.font = font_hardcode if is_hc else font_formula
                    c.number_format = fmt
                    c.alignment = align_right

        # Valuation Inputs
        ws_in["B46"] = "[Valuation inputs]"
        ws_in["B46"].font = font_section
        val_inputs = [
            (47, "Risk-free rate", rates.risk_free_rate, FORMAT_PERCENT),
            (48, "Beta", rates.beta, "0.00"),
            (49, "Equity risk premium", rates.equity_risk_premium, FORMAT_PERCENT),
            (50, "Pre-tax cost of debt", rates.pretax_cost_of_debt, FORMAT_PERCENT),
            (51, "Debt weight in capital (D/V)", rates.debt_weight, FORMAT_PERCENT),
            (52, "Terminal growth rate", rates.terminal_growth_rate, FORMAT_PERCENT),
            (53, f"Shares outstanding ({meta.shares_unit})", rates.shares_outstanding, "#,##0.0000"),
            (54, "Other liabilities grow with revenue (1/0)", int(assumed.other_liabilities_follow_revenue), "0"),
        ]
        for row, label, val, fmt in val_inputs:
            ws_in[f"B{row}"] = label
            ws_in[f"B{row}"].font = font_formula
            c = ws_in[f"C{row}"]
            c.value = val
            c.font = font_hardcode
            c.number_format = fmt
            c.alignment = align_right
        if meta.notes:
            ws_in["B56"] = "[Where the rates come from]"
            ws_in["B56"].font = font_section
            for row, note in enumerate(meta.notes, start=57):
                ws_in[f"B{row}"] = note
                ws_in[f"B{row}"].font = font_formula

        # ==========================================
        # 3. Income Statement (IS) Sheet
        # ==========================================
        ws_is = wb.create_sheet(title="IS")
        _setup_sheet(ws_is, f"{title} - Income Statement")

        ws_is["B4"] = "[Income statement]"
        ws_is["B4"].font = font_section

        # IS rows setup
        ws_is["B5"] = "Revenue"
        ws_is["B6"] = "COGS"
        ws_is["B7"] = "Gross profit"
        ws_is["B8"] = "Employee costs"
        ws_is["B9"] = "Other expenses"
        ws_is["B10"] = "EBITDA"
        ws_is["B11"] = "Depreciation"
        ws_is["B12"] = "EBIT"
        ws_is["B13"] = "Interest"
        ws_is["B14"] = "Profit before tax"
        ws_is["B15"] = "Tax"
        ws_is["B16"] = "Net profit (PAT)"

        ws_is["B18"] = "[Ratios]"
        ws_is["B18"].font = font_section
        ws_is["B19"] = "Revenue growth"
        ws_is["B20"] = "Gross margin"
        ws_is["B21"] = "EBITDA margin"
        ws_is["B22"] = "Net profit margin"

        # Link historical IS
        for col in hist_cols:
            ws_is[f"{col}5"] = f"=Inputs!{col}5"
            ws_is[f"{col}6"] = f"=Inputs!{col}6"
            ws_is[f"{col}8"] = f"=Inputs!{col}8"
            ws_is[f"{col}9"] = f"=Inputs!{col}9"
            ws_is[f"{col}11"] = f"=Inputs!{col}11"
            ws_is[f"{col}13"] = f"=Inputs!{col}13"
            ws_is[f"{col}15"] = f"=Inputs!{col}15"

        # Projected IS Formulas
        for prev, col in zip([base, *proj_cols], proj_cols):
            ws_is[f"{col}5"] = f"={prev}5*(1+Inputs!{col}32)"

        for col in proj_cols:
            ws_is[f"{col}6"] = f"={col}5*Inputs!{col}33"
            ws_is[f"{col}8"] = f"={col}5*Inputs!{col}34"
            ws_is[f"{col}9"] = f"={col}5*Inputs!{col}35"
            ws_is[f"{col}11"] = f"=Schedules!{col}18"
            ws_is[f"{col}13"] = f"=Schedules!{col}25"
            ws_is[f"{col}15"] = f"={col}14*Inputs!{col}43"

        # Common formulas across all columns C:J
        for col in all_cols:
            ws_is[f"{col}7"] = f"={col}5-{col}6"
            ws_is[f"{col}10"] = f"={col}7-{col}8-{col}9"
            ws_is[f"{col}12"] = f"={col}10-{col}11"
            ws_is[f"{col}14"] = f"={col}12-{col}13"
            ws_is[f"{col}16"] = f"={col}14-{col}15"

            # Ratios
            ws_is[f"{col}20"] = f"={col}7/{col}5"
            ws_is[f"{col}21"] = f"={col}10/{col}5"
            ws_is[f"{col}22"] = f"={col}16/{col}5"

        for prev, col in zip(all_cols, all_cols[1:]):
            ws_is[f"{col}19"] = f"={col}5/{prev}5-1"

        # Apply formatting to IS
        for col in all_cols:
            for r in [5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16]:
                cell = ws_is[f"{col}{r}"]
                cell.font = font_total if r in [7, 10, 12, 14, 16] else font_formula
                cell.number_format = FORMAT_AMOUNT
                cell.alignment = align_right
                if r in [7, 10, 12, 14]:
                    cell.border = Border(top=Side(style="thin", color="000000"))
                elif r == 16:
                    cell.border = border_total

            for r in [19, 20, 21, 22]:
                cell = ws_is[f"{col}{r}"]
                cell.font = font_formula
                cell.number_format = FORMAT_PERCENT
                cell.alignment = align_right

        # ==========================================
        # 4. Schedules Sheet
        # ==========================================
        ws_sch = wb.create_sheet(title="Schedules")
        _setup_sheet(ws_sch, f"{title} - Supporting Schedules")

        ws_sch["B4"] = "[Working capital]"
        ws_sch["B4"].font = font_section
        ws_sch["B5"] = "Receivable days"
        ws_sch["B6"] = "Inventory days"
        ws_sch["B7"] = "Payable days"
        ws_sch["B9"] = "Receivables"
        ws_sch["B10"] = "Inventory"
        ws_sch["B11"] = "Payables"
        ws_sch["B12"] = "Net working capital"
        ws_sch["B13"] = "Change in working capital"
        ws_sch["B14"] = "Growth in other liabilities"

        for col in hist_cols:
            ws_sch[f"{col}5"] = f"=Inputs!{col}22/IS!{col}5*365"
            ws_sch[f"{col}6"] = f"=IF(IS!{col}6=0,0,Inputs!{col}23/IS!{col}6*365)"
            ws_sch[f"{col}7"] = f"=IF(IS!{col}6=0,0,Inputs!{col}26/IS!{col}6*365)"
            ws_sch[f"{col}9"] = f"=Inputs!{col}22"
            ws_sch[f"{col}10"] = f"=Inputs!{col}23"
            ws_sch[f"{col}11"] = f"=Inputs!{col}26"

        for col in proj_cols:
            ws_sch[f"{col}5"] = f"=Inputs!{col}36"
            ws_sch[f"{col}6"] = f"=Inputs!{col}37"
            ws_sch[f"{col}7"] = f"=Inputs!{col}38"
            ws_sch[f"{col}9"] = f"={col}5/365*IS!{col}5"
            ws_sch[f"{col}10"] = f"={col}6/365*IS!{col}6"
            ws_sch[f"{col}11"] = f"={col}7/365*IS!{col}6"

        for col in all_cols:
            ws_sch[f"{col}12"] = f"={col}9+{col}10-{col}11"

        for prev, col in zip(all_cols, all_cols[1:]):
            ws_sch[f"{col}13"] = f"={col}12-{prev}12"

        for prev, col in zip([base, *proj_cols], proj_cols):
            ws_sch[f"{col}14"] = f"=BS!{col}16-BS!{prev}16"

        # Fixed Assets Schedule
        ws_sch["B15"] = "[Fixed assets]"
        ws_sch["B15"].font = font_section
        ws_sch["B16"] = "Opening net block"
        ws_sch["B17"] = "Capex"
        ws_sch["B18"] = "Depreciation"
        ws_sch["B19"] = "Closing net block"

        for col in hist_cols:
            ws_sch[f"{col}19"] = f"=Inputs!{col}24"

        for prev, col in zip([base, *proj_cols], proj_cols):
            ws_sch[f"{col}16"] = f"={prev}19"

        for col in proj_cols:
            ws_sch[f"{col}17"] = f"=IS!{col}5*Inputs!{col}39"
            ws_sch[f"{col}18"] = f"={col}16*Inputs!{col}40"
            ws_sch[f"{col}19"] = f"={col}16+{col}17-{col}18"

        # Debt Schedule
        ws_sch["B21"] = "[Debt]"
        ws_sch["B21"].font = font_section
        ws_sch["B22"] = "Opening debt"
        ws_sch["B23"] = "Repayment"
        ws_sch["B24"] = "Closing debt"
        ws_sch["B25"] = "Interest"

        for col in hist_cols:
            ws_sch[f"{col}24"] = f"=Inputs!{col}27"

        for prev, col in zip([base, *proj_cols], proj_cols):
            ws_sch[f"{col}22"] = f"={prev}24"

        for col in proj_cols:
            ws_sch[f"{col}23"] = f"=Inputs!{col}42"
            ws_sch[f"{col}24"] = f"=MAX(0,{col}22-{col}23)"
            ws_sch[f"{col}25"] = f"=AVERAGE({col}22,{col}24)*Inputs!{col}41"

        # Number formatting for Schedules
        for col in all_cols:
            for r in [5, 6, 7]:
                ws_sch[f"{col}{r}"].number_format = FORMAT_DAYS
                ws_sch[f"{col}{r}"].alignment = align_right
            for r in [9, 10, 11, 12, 13, 14, 16, 17, 18, 19, 22, 23, 24, 25]:
                cell = ws_sch[f"{col}{r}"]
                cell.number_format = FORMAT_AMOUNT
                cell.alignment = align_right
                if r in [12, 19, 24]:
                    cell.font = font_total

        # ==========================================
        # 5. Cash Flow (CF) Sheet
        # ==========================================
        ws_cf = wb.create_sheet(title="CF")
        _setup_sheet(ws_cf, f"{title} - Cash Flow Statement")

        ws_cf["B4"] = "[Operating]"
        ws_cf["B4"].font = font_section
        ws_cf["B5"] = "Net profit"
        ws_cf["B6"] = "Add: depreciation"
        ws_cf["B7"] = "Less: working capital, net of other liabs"
        ws_cf["B8"] = "Cash from operations"

        ws_cf["B9"] = "[Investing]"
        ws_cf["B9"].font = font_section
        ws_cf["B10"] = "Capex"
        ws_cf["B11"] = "Cash from investing"

        ws_cf["B12"] = "[Financing]"
        ws_cf["B12"].font = font_section
        ws_cf["B13"] = "Debt repayment"
        ws_cf["B14"] = "Dividends"
        ws_cf["B15"] = "Cash from financing"

        ws_cf["B17"] = "Net change in cash"
        ws_cf["B18"] = "Opening cash"
        ws_cf["B19"] = "Closing cash"

        for col in proj_cols:
            ws_cf[f"{col}5"] = f"=IS!{col}16"
            ws_cf[f"{col}6"] = f"=IS!{col}11"
            ws_cf[f"{col}7"] = f"=Schedules!{col}14-Schedules!{col}13"
            ws_cf[f"{col}8"] = f"=SUM({col}5:{col}7)"

            ws_cf[f"{col}10"] = f"=-Schedules!{col}17"
            ws_cf[f"{col}11"] = f"={col}10"

            ws_cf[f"{col}13"] = f"=-Schedules!{col}23"
            ws_cf[f"{col}14"] = f"=-IS!{col}16*Inputs!{col}44"
            ws_cf[f"{col}15"] = f"={col}13+{col}14"

            ws_cf[f"{col}17"] = f"={col}8+{col}11+{col}15"

        for prev, col in zip([base, *proj_cols], proj_cols):
            ws_cf[f"{col}18"] = f"=BS!{base}5" if col == first else f"={prev}19"
            ws_cf[f"{col}19"] = f"={col}18+{col}17"

        for col in proj_cols:
            for r in [5, 6, 7, 8, 10, 11, 13, 14, 15, 17, 18, 19]:
                cell = ws_cf[f"{col}{r}"]
                cell.font = font_total if r in [8, 11, 15, 17, 19] else font_formula
                cell.number_format = FORMAT_AMOUNT
                cell.alignment = align_right
                if r in [8, 11, 15]:
                    cell.border = Border(top=Side(style="thin", color="000000"))
                elif r == 19:
                    cell.border = border_total

        # ==========================================
        # 6. Balance Sheet (BS) Sheet
        # ==========================================
        ws_bs = wb.create_sheet(title="BS")
        _setup_sheet(ws_bs, f"{title} - Balance Sheet")

        ws_bs["B4"] = "[Assets]"
        ws_bs["B4"].font = font_section
        ws_bs["B5"] = "Cash"
        ws_bs["B6"] = "Receivables"
        ws_bs["B7"] = "Inventory"
        ws_bs["B8"] = "Net fixed assets"
        ws_bs["B9"] = "Goodwill, investments and other assets"
        ws_bs["B10"] = "Total assets"

        ws_bs["B11"] = "[Liabilities and equity]"
        ws_bs["B11"].font = font_section
        ws_bs["B12"] = "Payables"
        ws_bs["B13"] = "Debt"
        ws_bs["B14"] = "Share capital"
        ws_bs["B15"] = "Retained earnings"
        ws_bs["B16"] = "Other liabilities"
        ws_bs["B17"] = "Total liabilities and equity"
        ws_bs["B18"] = "Balance check (must be 0)"

        # Historical BS Links
        for col in hist_cols:
            ws_bs[f"{col}5"] = f"=Inputs!{col}21"
            ws_bs[f"{col}6"] = f"=Inputs!{col}22"
            ws_bs[f"{col}7"] = f"=Inputs!{col}23"
            ws_bs[f"{col}8"] = f"=Inputs!{col}24"
            ws_bs[f"{col}9"] = f"=Inputs!{col}20"
            ws_bs[f"{col}12"] = f"=Inputs!{col}26"
            ws_bs[f"{col}13"] = f"=Inputs!{col}27"
            ws_bs[f"{col}14"] = f"=Inputs!{col}28"
            ws_bs[f"{col}15"] = f"=Inputs!{col}29"
            ws_bs[f"{col}16"] = f"=Inputs!{col}25"

        # Projected BS Links
        for col in proj_cols:
            ws_bs[f"{col}5"] = f"=CF!{col}19"
            ws_bs[f"{col}6"] = f"=Schedules!{col}9"
            ws_bs[f"{col}7"] = f"=Schedules!{col}10"
            ws_bs[f"{col}8"] = f"=Schedules!{col}19"
            ws_bs[f"{col}12"] = f"=Schedules!{col}11"
            ws_bs[f"{col}13"] = f"=Schedules!{col}24"
            ws_bs[f"{col}14"] = f"={base}14"
            ws_bs[f"{col}9"] = f"={base}9"

        for prev, col in zip([base, *proj_cols], proj_cols):
            ws_bs[f"{col}15"] = f"={prev}15+IS!{col}16+CF!{col}14"
            ws_bs[f"{col}16"] = f"={prev}16*(1+Inputs!{col}32*Inputs!$C$54)"

        for col in all_cols:
            ws_bs[f"{col}10"] = f"=SUM({col}5:{col}9)"
            ws_bs[f"{col}17"] = f"=SUM({col}12:{col}16)"
            ws_bs[f"{col}18"] = f"=ROUND({col}10-{col}17,6)"

        for col in all_cols:
            for r in [5, 6, 7, 8, 9, 10, 12, 13, 14, 15, 16, 17, 18]:
                cell = ws_bs[f"{col}{r}"]
                cell.font = font_total if r in [10, 17, 18] else font_formula
                cell.number_format = FORMAT_AMOUNT
                cell.alignment = align_right
                if r in [10, 17]:
                    cell.border = border_total
                elif r == 18:
                    cell.border = Border(top=Side(style="thin", color="000000"), bottom=Side(style="thin", color="000000"))

        # ==========================================
        # 7. DCF & Valuation Sheet
        # ==========================================
        ws_dcf = wb.create_sheet(title="DCF")
        _setup_sheet(ws_dcf, f"{title} - DCF Valuation & Sensitivity")

        ws_dcf["B4"] = "[Free cash flow]"
        ws_dcf["B4"].font = font_section
        ws_dcf["B5"] = "EBIT"
        ws_dcf["B6"] = "Tax on EBIT"
        ws_dcf["B7"] = "NOPAT"
        ws_dcf["B8"] = "Add: depreciation"
        ws_dcf["B9"] = "Less: capex"
        ws_dcf["B10"] = "Less: working capital, net of other liabs"
        ws_dcf["B11"] = "Free cash flow to firm (FCFF)"

        for col in proj_cols:
            ws_dcf[f"{col}5"] = f"=IS!{col}12"
            ws_dcf[f"{col}6"] = f"={col}5*Inputs!${last}$43"
            ws_dcf[f"{col}7"] = f"={col}5-{col}6"
            ws_dcf[f"{col}8"] = f"=IS!{col}11"
            ws_dcf[f"{col}9"] = f"=Schedules!{col}17"
            ws_dcf[f"{col}10"] = f"=Schedules!{col}13-Schedules!{col}14"
            ws_dcf[f"{col}11"] = f"={col}7+{col}8-{col}9-{col}10"

            for r in range(5, 12):
                cell = ws_dcf[f"{col}{r}"]
                cell.font = font_total if r in [7, 11] else font_formula
                cell.number_format = FORMAT_AMOUNT
                cell.alignment = align_right
                if r == 11:
                    cell.border = border_total

        # Discount Rate WACC
        ws_dcf["B13"] = "[Discount rate]"
        ws_dcf["B13"].font = font_section
        ws_dcf["B14"] = "Cost of equity"
        ws_dcf["B15"] = "After-tax cost of debt"
        ws_dcf["B16"] = "WACC"

        ws_dcf["C14"] = "=Inputs!C47+Inputs!C48*Inputs!C49"
        ws_dcf["C15"] = f"=Inputs!C50*(1-Inputs!{last}43)"
        ws_dcf["C16"] = "=C14*(1-Inputs!C51)+C15*Inputs!C51"

        for r in [14, 15, 16]:
            cell = ws_dcf[f"C{r}"]
            cell.font = font_total if r == 16 else font_formula
            cell.number_format = FORMAT_PERCENT
            cell.alignment = align_right

        ws_dcf["B18"] = "[First year after the forecast]"
        ws_dcf["B18"].font = font_section
        kept = f"(1-Inputs!{last}43)"
        ws_dcf["B19"] = "FCFF if growth stopped (capex = wear)"
        ws_dcf["C19"] = f"=(IS!{last}10-Schedules!{last}19*Inputs!{last}40)*{kept}"
        ws_dcf["B20"] = "Added per 100% growth, less assets needed"
        ws_dcf["C20"] = f"=IS!{last}10*{kept}-Schedules!{last}19-(Schedules!{last}12-BS!{last}16*Inputs!C54)"
        ws_dcf["B21"] = "FCFF, everything growing at g"
        ws_dcf["C21"] = "=C19+C20*Inputs!C52"
        for r in [19, 20, 21]:
            cell = ws_dcf[f"C{r}"]
            cell.font = font_formula
            cell.number_format = FORMAT_AMOUNT
            cell.alignment = align_right

        # Discounting section
        ws_dcf["B23"] = "[Discounting]"
        ws_dcf["B23"].font = font_section
        ws_dcf["B24"] = "Year number"
        ws_dcf["B25"] = "Discount factor"
        ws_dcf["B26"] = "PV of FCFF"

        for i, col in enumerate(proj_cols):
            ws_dcf[f"{col}24"] = i + 1
            ws_dcf[f"{col}24"].font = font_hardcode
            ws_dcf[f"{col}24"].alignment = align_center

            ws_dcf[f"{col}25"] = f"=1/(1+$C$16)^{col}24"
            ws_dcf[f"{col}25"].font = font_formula
            ws_dcf[f"{col}25"].number_format = FORMAT_DISCOUNT_FACTOR
            ws_dcf[f"{col}25"].alignment = align_right

            ws_dcf[f"{col}26"] = f"={col}11*{col}25"
            ws_dcf[f"{col}26"].font = font_total
            ws_dcf[f"{col}26"].number_format = FORMAT_AMOUNT
            ws_dcf[f"{col}26"].alignment = align_right

        # Valuation Totals
        ws_dcf["B28"] = "[Valuation]"
        ws_dcf["B28"].font = font_section
        val_rows = [
            (29, "Sum of PV of FCFF", f"=SUM({first}26:{last}26)", FORMAT_AMOUNT),
            (30, "Terminal value", "=C21/(C16-Inputs!C52)", FORMAT_AMOUNT),
            (31, "PV of terminal value", f"=C30*{last}25", FORMAT_AMOUNT),
            (32, "Enterprise value", "=C29+C31", FORMAT_AMOUNT),
            (33, f"Less: debt ({years[n_hist - 1]})", f"=BS!{base}13", FORMAT_AMOUNT),
            (34, f"Add: cash ({years[n_hist - 1]})", f"=BS!{base}5", FORMAT_AMOUNT),
            (35, "Equity value", "=C32-C33+C34", FORMAT_AMOUNT),
            (36, f"Shares outstanding ({meta.shares_unit})", "=Inputs!C53", "#,##0.0000"),
            (37, f"Value per share ({currency})", "=C35/C36", FORMAT_SHARE_PRICE),
        ]
        for r, label, formula, fmt in val_rows:
            ws_dcf[f"B{r}"] = label
            cell = ws_dcf[f"C{r}"]
            cell.value = formula
            cell.font = font_total if r in [32, 35, 37] else font_formula
            cell.number_format = fmt
            cell.alignment = align_right
            if r == 37:
                cell.fill = PatternFill(start_color=FILL_LIGHT_GREEN, end_color=FILL_LIGHT_GREEN, fill_type="solid")
                cell.border = border_total

        # Sensitivity Matrix
        ws_dcf["B39"] = f"[Sensitivity: value per share ({currency})]"
        ws_dcf["B39"].font = font_section
        ws_dcf["B40"] = "WACC down, terminal growth across"
        ws_dcf["B41"] = "Terminal growth →"
        ws_dcf["B42"] = "WACC ↓"

        g_steps = [-0.010, -0.005, 0.0, 0.005, 0.010]
        sens_cols = ["D", "E", "F", "G", "H"]
        for col, g_val in zip(sens_cols, g_steps):
            c = ws_dcf[f"{col}41"]
            c.value = f"=Inputs!$C$52+({g_val})"
            c.font = font_formula
            c.number_format = FORMAT_PERCENT
            c.alignment = align_center

        wacc_formulas = [
            (42, "=$C$16-0.02"),
            (43, "=$C$16-0.01"),
            (44, "=$C$16"),
            (45, "=$C$16+0.01"),
            (46, "=$C$16+0.02"),
        ]
        for r, form in wacc_formulas:
            c = ws_dcf[f"C{r}"]
            c.value = form
            c.font = font_formula
            c.number_format = FORMAT_PERCENT
            c.alignment = align_right

        # Two-way sensitivity formula
        sens_formula = (
            "=IF(" + too_close_in_excel("$C{r}", "{col}$41", "$C$44", "$F$41") + ',"n/a",(NPV($C{r},$' + first + "$11:$" + last + "$11)"
            "+($C$19+$C$20*{col}$41)/($C{r}-{col}$41)/(1+$C{r})^" + str(len(proj_cols)) + "-$C$33+$C$34)/$C$36)"
        )
        for r in range(42, 47):
            for col in sens_cols:
                c = ws_dcf[f"{col}{r}"]
                c.value = sens_formula.format(r=r, col=col)
                c.font = font_formula
                c.number_format = FORMAT_SHARE_PRICE
                c.alignment = align_right

        # Conditional formatting: 3-Color Scale heatmap
        rule = ColorScaleRule(
            start_type="min", start_color="F8696B",  # Red (low)
            mid_type="percentile", mid_value=50, mid_color="FFEB84",  # Yellow (mid)
            end_type="max", end_color="63BE7B"  # Green (high)
        )
        ws_dcf.conditional_formatting.add("D42:H46", rule)

        # ==========================================
        # 8. Checks Sheet
        # ==========================================
        ws_chk = wb.create_sheet(title="Checks")
        _setup_sheet(ws_chk, f"{title} - Model Integrity Checks")
        ws_chk["B4"] = "[Model checks]"
        ws_chk["B4"].font = font_section
        ws_chk["B5"] = "Balance sheet balances every year"
        ws_chk["B5"].font = font_formula
        ws_chk["C5"] = f'=IF(MAX(BS!C18:{last}18,-MIN(BS!C18:{last}18))<{CHECK_TOLERANCE},"OK","ERROR")'
        ws_chk["C5"].font = Font(name="Calibri", size=12, bold=True, color="008000")
        ws_chk["C5"].alignment = align_center

        # ==========================================
        # 9. Audit Trail Sheet
        # ==========================================
        ws_aud = wb.create_sheet(title="09_Audit_Trail")
        ws_aud.views.sheetView[0].showGridLines = True
        ws_aud["B1"] = "AUDIT TRAIL"
        ws_aud["B1"].font = font_title
        ws_aud["B2"] = "Fingerprints of the data and results, made by the software. This is not an audit."
        ws_aud["B2"].font = Font(name="Calibri", size=10, italic=True, color="595959")

        solved = self._solved_model()
        certificate = solved.audit_certificate
        max_discrepancy = max((float(c.max_discrepancy) for c in certificate.checks), default=0.0)
        prov = build_provenance_ledger(
            job_id=f"ENGINE-{meta.ticker}",
            raw_input=self.config.to_dict(),
            coa_mapping={"revenue": "REPORTED_REVENUE", "assets": "REPORTED_ASSETS"},
            model_data={
                "revenue": solved.income_statement.revenue[-1],
                "ebitda": solved.income_statement.ebitda[-1],
                "bs_total_assets": solved.balance_sheet.total_assets[-1],
                "cf_operating": solved.cash_flow.cash_from_operations[-1],
                "enterprise_value": solved.enterprise_value,
                "equity_value": solved.equity_value,
                "value_per_share": solved.value_per_share,
            },
            invariant_status={"all_passed": certificate.is_valid, "overall_status": certificate.overall_status,
                              "max_discrepancy": max_discrepancy},
        )
        merkle_root = prov.stage_4_merkle_root_sha256

        ws_aud["B4"] = "[Tamper-Evident Provenance Chain]"
        ws_aud["B4"].font = font_section

        checks = f"{'Passed' if certificate.is_valid else 'Need review'} (largest difference {difference_text(max_discrepancy)})"
        p_items = [
            (5, "Merkle Root SHA-256 (Stage 4)", merkle_root, True),
            (6, "Stage 1: Raw Ingestion Input SHA-256", prov.stage_1_raw_input_sha256, False),
            (7, "Stage 2: Chart-of-Accounts Mapping SHA-256", prov.stage_2_coa_mapping_sha256, False),
            (8, "Stage 3: Solved 3-Statement & DCF Output SHA-256", prov.stage_3_model_solve_sha256, False),
            (9, "Accounting checks", checks, True),
        ]
        for row, label, val, is_bold in p_items:
            ws_aud[f"B{row}"] = label
            ws_aud[f"B{row}"].font = font_section if is_bold else font_formula
            ws_aud[f"C{row}"] = val
            colour = "B91C1C" if val == checks and not certificate.is_valid else "008000" if is_bold else "000000"
            ws_aud[f"C{row}"].font = Font(name="Consolas", size=9, bold=is_bold, color=colour)

        ws_aud["B11"] = "[Line-Level Financial Deliverable Lineage Nodes]"
        ws_aud["B11"].font = font_section

        col_heads = ["Output Metric", "Sheet and row in the client pack workbook", "Source Tag", "Formula", "Value", "Node SHA-256 Fingerprint"]
        for c_i, h in enumerate(col_heads, start=2):
            cell = ws_aud.cell(row=12, column=c_i, value=h)
            cell.font = font_header
            cell.fill = fill_header

        for idx, node in enumerate(prov.lineage_nodes, start=13):
            ws_aud.cell(row=idx, column=2, value=node.output_metric).font = font_formula
            ws_aud.cell(row=idx, column=3, value=node.target_cell_ref).font = Font(name="Consolas", size=9)
            ws_aud.cell(row=idx, column=4, value=node.source_gl_or_xbrl).font = Font(name="Consolas", size=9)
            ws_aud.cell(row=idx, column=5, value=node.formula.lstrip("=")).font = font_formula
            ws_aud.cell(row=idx, column=6, value=node.value).font = font_formula
            ws_aud.cell(row=idx, column=7, value=node.node_sha256).font = Font(name="Consolas", size=9)

        try:
            wb.properties.keywords = f"MerkleRoot:{merkle_root};AccountingChecks:{certificate.overall_status}"
        except Exception:
            pass

        # Format column widths across all worksheets
        for ws in wb.worksheets:
            ws.column_dimensions["A"].width = 4
            ws.column_dimensions["B"].width = 38
            for col_l in [get_column_letter(i) for i in range(3, max(15, 4 + len(years)))]:
                ws.column_dimensions[col_l].width = 14

        wb.calculation.fullCalcOnLoad = True
        wb.save(output_path)
        return output_path
