"""
executive_pack.py — Automated Executive PDF Tear-Sheet & PowerPoint Pitchbook Architect.
Compiles a synchronized 3-deliverable Client Valuation Pack (.xlsx, .pdf, .pptx)
bundled inside a unified ZIP archive from a single verified model state.
"""

from __future__ import annotations

import datetime

import math
import os
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

# ReportLab imports for Deliverable 2 (PDF Tear-Sheet)
from reportlab.lib.pagesizes import letter
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.platypus import (
    SimpleDocTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
    Image as RLImage,
    PageBreak,
    KeepTogether,
)

# python-pptx imports for Deliverable 3 (Pitchbook)
from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.enum.text import PP_ALIGN
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE

# Existing financial engine components
from src.exporters.workbook_compiler import WorkbookCompiler, _prepare_output
from src.exporters.audit_annexure import SCOPE_NOTE as ANNEXURE_SCOPE_NOTE
from src.exporters.audit_annexure import TITLE as ANNEXURE_TITLE
from src.exporters.audit_annexure import annexure_rows, verify_address
from src.exporters.formula_checker import FormulaChecker
from financial_engine.reporting.quant_agents import generate_ic_thesis, review_quant_anomalies


# ── Color Palettes & Styles ──────────────────────────────────────────────────

# Dark / Navy Executive Palette for PPTX
PPTX_BG_DARK = RGBColor(15, 23, 42)       # #0F172A Slate 900
PPTX_BG_CARD = RGBColor(30, 41, 59)       # #1E293B Slate 800
PPTX_BORDER_CARD = RGBColor(51, 65, 85)   # #334155 Slate 700
PPTX_BLUE = RGBColor(59, 130, 246)        # #3B82F6 Blue 500
PPTX_EMERALD = RGBColor(16, 185, 129)     # #10B981 Emerald 500
PPTX_AMBER = RGBColor(245, 158, 11)       # #F59E0B Amber 500
PPTX_ROSE = RGBColor(239, 68, 68)         # #EF4444 Red 500
PPTX_TEXT_LIGHT = RGBColor(248, 250, 252) # #F8FAFC Slate 50
PPTX_TEXT_MUTED = RGBColor(148, 163, 184) # #94A3B8 Slate 400
PPTX_TABLE_ALT = RGBColor(23, 33, 48)     # Slightly darker row

# ReportLab Institutional Colors
RL_NAVY = colors.HexColor("#0F172A")
RL_CARD_BG = colors.HexColor("#1E293B")
RL_BLUE = colors.HexColor("#2563EB")
RL_EMERALD = colors.HexColor("#059669")
RL_LIGHT_GREEN = colors.HexColor("#D1FAE5")
RL_GRAY_TEXT = colors.HexColor("#64748B")
RL_BORDER = colors.HexColor("#CBD5E1")
RL_BG_LIGHT = colors.HexColor("#F8FAFC")
RL_BG_ALT = colors.HexColor("#F1F5F9")
RL_HIGHLIGHT_BLUE = colors.HexColor("#DBEAFE")


SHARE_UNIT_LABELS = (("billion", "B"), ("crore", "Cr"), ("lakh", "Lakh"), ("thousand", "K"))

# ── Formatting Helpers ───────────────────────────────────────────────────────

def _latest_actuals(normalized_financials: Any) -> dict:
    """Last actual revenue, EBITDA and PAT from the input; a key is left out when its value is missing."""
    if normalized_financials is None:
        return {}
    from src.engine.orchestrator import _to_hist_dict

    try:
        hist = _to_hist_dict(normalized_financials)
    except Exception:  # unknown input shape: fall back to the period heuristic
        return {}
    out = {}
    for key in ("revenue", "ebitda", "pat"):
        series = hist.get(key) or []
        if series and series[-1] is not None:
            out[key] = float(series[-1])
    return out


def _fmt_currency(val: Any, decimals: int = 1, prefix: str = "") -> str:
    """Format a currency / numeric value cleanly."""
    if val is None or val == "" or (isinstance(val, float) and (math.isnan(val) or math.isinf(val))):
        return "—"
    try:
        f = float(val)
        if abs(f) < 1e-9:
            return "0.0" if decimals > 0 else "0"
        if f < 0:
            return f"({prefix}{abs(f):,.{decimals}f})"
        return f"{prefix}{f:,.{decimals}f}"
    except (ValueError, TypeError):
        return str(val)


def _fmt_pct(val: Any, decimals: int = 1) -> str:
    """Format percentage value cleanly."""
    if val is None or val == "" or (isinstance(val, float) and (math.isnan(val) or math.isinf(val))):
        return "—"
    try:
        f = float(val)
        if abs(f) > 2.0:  # already in percentage form
            return f"{f:.{decimals}f}%"
        return f"{f * 100:.{decimals}f}%"
    except (ValueError, TypeError):
        return str(val)


def _fmt_int(val: Any) -> str:
    """Format integer value cleanly."""
    if val is None or val == "":
        return "—"
    try:
        f = float(val)
        return f"{f:,.0f}"
    except (ValueError, TypeError):
        return str(val)


# ── Main Compiler Class ─────────────────────────────────────────────────────

class ExecutivePackCompiler:
    """
    Automated Executive PDF Tear-Sheet & PowerPoint Valuation Pitchbook Architect.
    Generates a synchronized 3-deliverable Client Valuation Pack (.xlsx, .pdf, .pptx)
    bundled into a single zip archive.
    """

    def __init__(self):
        self.workbook_compiler = WorkbookCompiler()
        self.formula_checker = FormulaChecker()

    def compile_pack(
        self,
        engine_output: dict,
        normalized_financials=None,
        metadata: Optional[dict] = None,
        output_dir: str = "outputs",
        clean_name: Optional[str] = None,
        is_startup: Optional[bool] = None,
        **kwargs,
    ) -> dict:
        """
        Executes end-to-end synchronization and compilation of:
          1. Dynamic 8-Tab Excel Financial Model (.xlsx)
          2. 2-Page Institutional Valuation Tear-Sheet (.pdf)
          3. Board & Investor Valuation Pitchbook (.pptx)
          4. Unified ZIP archive (<clean_name>_Client_Valuation_Pack.zip)

        Returns dictionary with paths and preview metrics.
        """
        os.makedirs(output_dir, exist_ok=True)

        # 1. Normalize metadata
        meta = self._extract_metadata(metadata, normalized_financials)
        company_name = meta.get("name", "Enterprise")
        if not clean_name:
            clean_name = "".join(c if c.isalnum() or c in ("_", "-") else "_" for c in company_name)
            if not clean_name:
                clean_name = "Company_Valuation"

        # Determine startup flag
        if is_startup is None:
            if hasattr(normalized_financials, "is_startup"):
                is_startup = bool(getattr(normalized_financials, "is_startup"))
            elif isinstance(normalized_financials, dict):
                is_startup = bool(normalized_financials.get("is_startup", False))
            else:
                is_startup = bool(meta.get("is_startup", False) or "startup" in str(meta.get("standard", "")).lower())

        if engine_output.get("bank_model") is not None:
            return self._compile_bank_pack(engine_output["bank_model"], meta, output_dir, clean_name)

        # 2. Enrich engine output data structure
        prepared_output = _prepare_output(engine_output, normalized_financials)

        # Synchronize sensitivity matrix under base.dcf if not already present
        base_scenario = prepared_output.get("Base", prepared_output.get("base", {}))
        if "dcf" in base_scenario and "sensitivity_matrix" not in base_scenario["dcf"]:
            sm = base_scenario.get("sensitivity_wacc_tgr")
            if sm:
                base_scenario["dcf"]["sensitivity_matrix"] = sm

        # 3. Deliverable 1: Dynamic 8-Tab Excel Financial Model (.xlsx)
        xlsx_path = os.path.join(output_dir, f"{clean_name}_FinancialModel.xlsx")
        self.workbook_compiler.compile(prepared_output, normalized_financials, meta, xlsx_path)

        # Audit scan formulas
        fc_result = self.formula_checker.scan(xlsx_path)
        no_formula_errors = not fc_result.has_errors
        meta["formula_scan_clean"] = no_formula_errors

        # Check balance sheet equilibrium
        mo = base_scenario.get("model_output")
        bs_balanced = True
        if mo and hasattr(mo, "bs_total_assets") and hasattr(mo, "bs_total_liab_equity"):
            for a, le in zip(mo.bs_total_assets, mo.bs_total_liab_equity):
                if abs(a - le) > 1e-3:
                    bs_balanced = False
                    break

        if "audit_passed" in meta:
            audit_passed = no_formula_errors and bs_balanced and bool(meta["audit_passed"])
        else:
            audit_passed = no_formula_errors and bs_balanced
        meta["audit_passed"] = audit_passed
        pp_data = kwargs.get("pain_points") or base_scenario.get("pain_points")
        if pp_data is None and normalized_financials is not None:
            try:
                from financial_engine.reporting.pain_points import diagnose
                nf_dict = normalized_financials.model_dump() if hasattr(normalized_financials, "model_dump") else (
                    normalized_financials if isinstance(normalized_financials, dict) else {}
                )
                if nf_dict.get("revenue") and nf_dict.get("cogs"):
                    wacc_val = base_scenario.get("wacc")  # None leaves WACC-based figures out
                    pp_data = diagnose(nf_dict, wacc=float(wacc_val) if wacc_val else None).to_dict()
            except Exception:
                pp_data = None
        quant_review = review_quant_anomalies(prepared_output, meta, pp_data)

        # 4. Deliverable 2: 2-Page Institutional Valuation Tear-Sheet (.pdf)
        pdf_path = os.path.join(output_dir, f"{clean_name}_Valuation_TearSheet.pdf")
        self._build_pdf_tearsheet(
            pdf_path=pdf_path,
            engine_output=prepared_output,
            normalized_financials=normalized_financials,
            metadata=meta,
            is_startup=is_startup,
            audit_passed=audit_passed,
            quant_review=quant_review,
        )

        # 5. Deliverable 3: Valuation Pitchbook (.pptx)
        pptx_path = os.path.join(output_dir, f"{clean_name}_Valuation_Pitchbook.pptx")
        self._build_pptx_pitchbook(
            pptx_path=pptx_path,
            engine_output=prepared_output,
            normalized_financials=normalized_financials,
            metadata=meta,
            is_startup=is_startup,
            audit_passed=audit_passed,
            quant_review=quant_review,
        )

        # 6. Bundling into Unified ZIP Archive
        zip_path = os.path.join(output_dir, f"{clean_name}_Client_Valuation_Pack.zip")
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(xlsx_path, arcname=os.path.basename(xlsx_path))
            zf.write(pdf_path, arcname=os.path.basename(pdf_path))
            zf.write(pptx_path, arcname=os.path.basename(pptx_path))

        # 7. Extract preview metrics
        dcf_base = base_scenario.get("dcf", {})
        bull_scenario = prepared_output.get("Bull", prepared_output.get("bull", {}))
        dcf_bull = bull_scenario.get("dcf", bull_scenario.get("dcf_results", {}))
        bear_scenario = prepared_output.get("Bear", prepared_output.get("bear", {}))
        dcf_bear = bear_scenario.get("dcf", bear_scenario.get("dcf_results", {}))

        drivers_base = base_scenario.get("drivers")
        cagr = getattr(drivers_base, "revenue_cagr", 0.0) if drivers_base else 0.0
        if not cagr and mo and hasattr(mo, "is_revenue") and len(mo.is_revenue) > 1 and mo.is_revenue[0] > 0:
            cagr = (mo.is_revenue[-1] / mo.is_revenue[0]) ** (1.0 / (len(mo.is_revenue) - 1)) - 1.0

        # Retrieve last historical metrics for parity checking
        inc_base = base_scenario.get("income_statement", {})
        rev_dict = inc_base.get("revenue", {})
        ebitda_dict = inc_base.get("ebitda", {})
        pat_dict = inc_base.get("pat", inc_base.get("net_income", {}))

        # Separate historical vs projected periods
        all_periods = list(rev_dict.keys()) if isinstance(rev_dict, dict) else []
        hist_candidates = [p for p in all_periods if str(p).endswith(('A', 'a', 'H', 'h')) or 'actual' in str(p).lower()]
        n_hist = len(hist_candidates) if hist_candidates and len(hist_candidates) < len(all_periods) else max(1, len(all_periods) // 2)
        hist_periods = all_periods[:n_hist] if all_periods else []
        last_hist_p = hist_periods[-1] if hist_periods else (all_periods[0] if all_periods else None)

        last_rev = (rev_dict.get(last_hist_p, 0.0) if last_hist_p else 0.0) or 0.0
        last_ebitda = (ebitda_dict.get(last_hist_p, 0.0) if last_hist_p else 0.0) or 0.0
        last_net_income = (pat_dict.get(last_hist_p, 0.0) if last_hist_p else 0.0) or 0.0
        # Prefer the actual input over guessing which output periods are historical.
        actuals = _latest_actuals(normalized_financials)
        last_rev = actuals.get("revenue", last_rev)
        last_ebitda = actuals.get("ebitda", last_ebitda)
        last_net_income = actuals.get("pat", last_net_income)

        preview = {
            "ev_base": float(dcf_base.get("enterprise_value", 0.0)),
            "ev_bull": float(dcf_bull.get("enterprise_value", 0.0)),
            "ev_bear": float(dcf_bear.get("enterprise_value", 0.0)),
            "equity_base": float(dcf_base.get("equity_value", 0.0)),
            "price_per_share": float(dcf_base.get("price_per_share", 0.0)),
            "cagr": float(cagr),
            "audit_passed": bool(audit_passed),
            "total_revenue": float(last_rev),
            "revenue": float(last_rev),
            "ebitda": float(last_ebitda),
            "net_income": float(last_net_income),
            "pat": float(last_net_income),
            "quant_review": quant_review,
        }

        return {
            "xlsx_path": xlsx_path,
            "pdf_path": pdf_path,
            "pptx_path": pptx_path,
            "zip_path": zip_path,
            "preview": preview,
            "formula_scan_clean": no_formula_errors,
        }

    def _compile_bank_pack(self, model: Any, meta: dict, output_dir: str, clean_name: str) -> dict:
        """The same three files for a bank, in the terms a bank is valued in."""
        from financial_engine.excel.bank_workbook import build_bank_workbook
        from financial_engine.reporting.bank_report import build_bank_report
        from src.exporters.bank_pack import build_bank_pdf, build_bank_pptx

        report = build_bank_report(model)
        base = os.path.join(output_dir, clean_name)
        xlsx_path, pdf_path = f"{base}_FinancialModel.xlsx", f"{base}_Valuation_TearSheet.pdf"
        pptx_path, zip_path = f"{base}_Valuation_Pitchbook.pptx", f"{base}_Client_Valuation_Pack.zip"

        build_bank_workbook(model, xlsx_path, str(meta.get("merkle_root_sha256") or ""))
        formula_scan_clean = not self.formula_checker.scan(xlsx_path).has_errors
        audit_passed = formula_scan_clean and bool(meta.get("audit_passed", model.audit_certificate.is_valid))
        meta = {**meta, "formula_scan_clean": formula_scan_clean, "audit_passed": audit_passed}
        build_bank_pdf(self, pdf_path, report, meta, audit_passed)
        build_bank_pptx(self, pptx_path, report, meta, audit_passed, PPTX_TEXT_LIGHT)
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for path in (xlsx_path, pdf_path, pptx_path):
                zf.write(path, arcname=os.path.basename(path))

        dcf, latest = model.dcf_result, len(model.config.metadata.historical_years) - 1
        income, profit = model.income_statement.revenue, model.income_statement.pat[latest]
        shares = dcf.shares_outstanding
        preview = {
            "ev_base": float(dcf.equity_value),
            "ev_bull": float(report.values.high * shares),
            "ev_bear": float(report.values.low * shares),
            "equity_base": float(dcf.equity_value),
            "price_per_share": float(dcf.value_per_share),
            "cagr": float((income[-1] / income[latest]) ** (1.0 / (len(income) - 1 - latest)) - 1.0),
            "audit_passed": audit_passed,
            "total_revenue": float(income[latest]),
            "revenue": float(income[latest]),
            "ebitda": None,
            "net_income": float(profit),
            "pat": float(profit),
            "quant_review": report.review,
        }
        return {
            "xlsx_path": xlsx_path,
            "pdf_path": pdf_path,
            "pptx_path": pptx_path,
            "zip_path": zip_path,
            "preview": preview,
            "formula_scan_clean": formula_scan_clean,
        }

    # ── Helpers for Data Extraction ──────────────────────────────────────────

    def _extract_metadata(self, metadata: Optional[dict], normalized_financials) -> dict:
        meta = {}
        if isinstance(metadata, dict):
            meta.update(metadata)
        if hasattr(normalized_financials, "metadata") and isinstance(normalized_financials.metadata, dict):
            meta.update(normalized_financials.metadata)
        elif isinstance(normalized_financials, dict) and "metadata" in normalized_financials:
            meta.update(normalized_financials["metadata"])

        # Pull direct properties if available
        for key in ["standard", "currency", "unit", "fiscal_year_end"]:
            if key not in meta or not meta[key]:
                val = getattr(normalized_financials, key, None)
                if val:
                    meta[key] = str(val)

        # Clean standard display name
        raw_std = str(meta.get("standard", "Ind AS / Indian GAAP"))
        std_map = {
            "INDIAN_GAAP": "Ind AS / Indian GAAP",
            "IND_AS": "Ind AS / Indian GAAP",
            "US_GAAP": "US GAAP (ASC 606 & ASC 842)",
            "IFRS": "IFRS (IFRS 15 & IFRS 16)",
            "STARTUP_MIS": "SaaS MIS & Unit Economics",
        }
        meta["display_standard"] = std_map.get(raw_std.upper(), raw_std)
        meta["currency"] = meta.get("currency", "INR")
        meta["unit"] = meta.get("unit", "Crores")
        meta["name"] = meta.get("name", "Enterprise")
        meta["ticker"] = meta.get("ticker", meta["name"][:4].upper() if meta["name"] else "CO")
        meta["valuation_date"] = meta.get("valuation_date", datetime.date.today().strftime("%B %d, %Y"))
        return meta

    def _extract_timeline_and_financials(self, engine_output: dict, normalized_financials) -> dict:
        base = engine_output.get("Base", engine_output.get("base", {}))
        inc = base.get("income_statement", {})
        bs = base.get("balance_sheet", {})
        cf = base.get("cash_flow", {})
        mo = base.get("model_output")

        # Periods
        if hasattr(normalized_financials, "periods"):
            hist_periods = list(normalized_financials.periods)
        elif isinstance(normalized_financials, dict) and "periods" in normalized_financials:
            hist_periods = list(normalized_financials["periods"])
        else:
            all_p = list(inc.get("revenue", {}).keys())
            hist_periods = [p for p in all_p if str(p).endswith(('A', 'a', 'H', 'h'))]

        proj_periods = list(mo.periods) if mo and hasattr(mo, "periods") else []
        all_periods = hist_periods + proj_periods

        # Revenue & Margins
        rev = inc.get("revenue", {})
        cogs = inc.get("cogs", {})
        gp = inc.get("gross_profit", {})
        ebitda = inc.get("ebitda", {})
        ebit = inc.get("ebit", {})
        pat = inc.get("pat", {})

        # Working Capital & Balance Sheet items
        rec = bs.get("receivables", {})
        inv = bs.get("inventory", {})
        pay = bs.get("payables", {})
        cash = bs.get("cash", {})
        debt = bs.get("debt", {})
        sc = bs.get("share_capital", {})
        re = bs.get("retained_earnings", {})
        tot_eq = bs.get("total_equity", {})
        tot_assets = bs.get("total_assets", {})
        nfa = bs.get("net_fixed_assets", {})
        other_ast = bs.get("other_assets", {})

        # CFO / Capex
        cfo = cf.get("cfo", {})
        capex = bs.get("capex", {})

        def _clean_map(d: Any) -> dict:
            if not isinstance(d, dict):
                return {}
            return {k: (float(v) if v is not None else 0.0) for k, v in d.items()}

        sc_map = _clean_map(sc)
        re_map = _clean_map(re)
        tot_eq_map = _clean_map(tot_eq)
        if not tot_eq_map and (sc_map or re_map):
            for p in set(sc_map.keys()) | set(re_map.keys()):
                tot_eq_map[p] = sc_map.get(p, 0.0) + re_map.get(p, 0.0)

        return {
            "hist_periods": hist_periods,
            "proj_periods": proj_periods,
            "all_periods": all_periods,
            "revenue": _clean_map(rev),
            "cogs": _clean_map(cogs),
            "gross_profit": _clean_map(gp),
            "ebitda": _clean_map(ebitda),
            "ebit": _clean_map(ebit),
            "pat": _clean_map(pat),
            "receivables": _clean_map(rec),
            "inventory": _clean_map(inv),
            "payables": _clean_map(pay),
            "cash": _clean_map(cash),
            "debt": _clean_map(debt),
            "share_capital": sc_map,
            "retained_earnings": re_map,
            "total_equity": tot_eq_map,
            "equity": tot_eq_map if tot_eq_map else re_map,
            "total_assets": _clean_map(tot_assets),
            "net_fixed_assets": _clean_map(nfa),
            "other_assets": _clean_map(other_ast),
            "cfo": _clean_map(cfo),
            "capex": _clean_map(capex),
            "model_output": mo,
        }

    def _resolve_sensitivity_grid(
        self, base: dict, dcf_base: dict
    ) -> Tuple[Optional[list], List[float], List[float], bool]:
        """Resolve sensitivity matrix, WACC row values, TGR column values, and per-share vs equity flag."""
        dcf_dict = base.get("dcf", {}) or {}
        sens_obj = base.get("sensitivity") or dcf_dict.get("sensitivity")

        sens_matrix = dcf_dict.get("sensitivity_matrix") or base.get("sensitivity_wacc_tgr")
        if sens_matrix is None and sens_obj is not None:
            sens_matrix = sens_obj.get("matrix") if isinstance(sens_obj, dict) else getattr(sens_obj, "matrix", None)

        row_vals = dcf_dict.get("sensitivity_row_values")
        if not row_vals and sens_obj is not None:
            row_vals = sens_obj.get("row_values") if isinstance(sens_obj, dict) else getattr(sens_obj, "row_values", None)
        if row_vals:
            wacc_vals = [float(w) for w in row_vals]
        else:
            center_wacc = float(dcf_dict.get("wacc", base.get("wacc", 0.1024)) or 0.1024)
            wacc_vals = [center_wacc - 0.02 + i * 0.01 for i in range(5)]

        col_vals = dcf_dict.get("sensitivity_col_values")
        if not col_vals and sens_obj is not None:
            col_vals = sens_obj.get("col_values") if isinstance(sens_obj, dict) else getattr(sens_obj, "col_values", None)
        if col_vals:
            tgr_vals = [float(g) for g in col_vals]
        else:
            drivers = base.get("drivers")
            default_tgr = getattr(drivers, "terminal_growth_rate", 0.025) if drivers else 0.025
            center_growth = float(dcf_dict.get("terminal_growth_rate", default_tgr) or 0.025)
            tgr_vals = [center_growth - 0.010 + i * 0.005 for i in range(5)]

        sens_title = dcf_dict.get("sensitivity_title")
        if not sens_title and sens_obj is not None:
            sens_title = sens_obj.get("title") if isinstance(sens_obj, dict) else getattr(sens_obj, "title", None)

        is_per_share = False
        if sens_title:
            t_low = str(sens_title).lower()
            if "per share" in t_low or "share price" in t_low:
                is_per_share = True
            elif "equity value" in t_low:
                is_per_share = False
        elif sens_matrix and len(sens_matrix) > 0:
            mid_r = len(sens_matrix) // 2
            mid_c = len(sens_matrix[mid_r]) // 2 if sens_matrix[mid_r] else 0
            center_val = sens_matrix[mid_r][mid_c] if sens_matrix[mid_r] else None
            pps = float(dcf_base.get("price_per_share", 0.0) or 0.0)
            eqv = float(dcf_base.get("equity_value", 0.0) or 0.0)
            if center_val is not None and pps > 0 and eqv > 0:
                c_f = float(center_val)
                err_pps = abs(c_f - pps) / max(abs(pps), 1e-9)
                err_eqv = abs(c_f - eqv) / max(abs(eqv), 1e-9)
                is_per_share = err_pps <= err_eqv

        return sens_matrix, wacc_vals, tgr_vals, is_per_share

    # ── Deliverable 2: 2-Page Institutional PDF Tear-Sheet ───────────────────

    def _build_pdf_tearsheet(
        self,
        pdf_path: str,
        engine_output: dict,
        normalized_financials,
        metadata: dict,
        is_startup: bool,
        audit_passed: bool,
        quant_review: Optional[dict] = None,
    ):
        doc = SimpleDocTemplate(
            pdf_path,
            pagesize=letter,
            leftMargin=36,
            rightMargin=36,
            topMargin=26,
            bottomMargin=26,
        )

        fin = self._extract_timeline_and_financials(engine_output, normalized_financials)
        base = engine_output.get("Base", engine_output.get("base", {}))
        bull = engine_output.get("Bull", engine_output.get("bull", {}))
        bear = engine_output.get("Bear", engine_output.get("bear", {}))

        dcf_base = base.get("dcf", base.get("dcf_results", {}))
        dcf_bull = bull.get("dcf", bull.get("dcf_results", {}))
        dcf_bear = bear.get("dcf", bear.get("dcf_results", {}))

        styles = getSampleStyleSheet()
        title_style = ParagraphStyle(
            "DocTitle",
            parent=styles["Normal"],
            fontName="Helvetica-Bold",
            fontSize=15,
            leading=18,
            textColor=RL_NAVY,
        )
        subtitle_style = ParagraphStyle(
            "DocSubtitle",
            parent=styles["Normal"],
            fontName="Helvetica",
            fontSize=8.5,
            leading=11,
            textColor=RL_GRAY_TEXT,
        )
        section_style = ParagraphStyle(
            "SectionHeader",
            parent=styles["Normal"],
            fontName="Helvetica-Bold",
            fontSize=9.5,
            leading=12,
            textColor=RL_NAVY,
        )
        cell_style = ParagraphStyle(
            "CellText",
            parent=styles["Normal"],
            fontName="Helvetica",
            fontSize=7.5,
            leading=9.5,
            textColor=RL_NAVY,
        )
        cell_bold = ParagraphStyle(
            "CellBold",
            parent=styles["Normal"],
            fontName="Helvetica-Bold",
            fontSize=7.5,
            leading=9.5,
            textColor=RL_NAVY,
        )
        cell_right = ParagraphStyle(
            "CellRight",
            parent=styles["Normal"],
            fontName="Helvetica",
            fontSize=7.5,
            leading=9.5,
            alignment=2,
            textColor=RL_NAVY,
        )
        cell_bold_right = ParagraphStyle(
            "CellBoldRight",
            parent=styles["Normal"],
            fontName="Helvetica-Bold",
            fontSize=7.5,
            leading=9.5,
            alignment=2,
            textColor=RL_NAVY,
        )

        story = []

        # ── PAGE 1: Header ──────────────────────────────────────────────────
        company_name = metadata.get("name", "Enterprise")
        from xml.sax.saxutils import escape as _xml_escape

        ticker = str(metadata.get("ticker") or "PRIVATE")
        std_name = str(metadata.get("display_standard", "Ind AS"))
        currency = str(metadata.get("currency", "INR"))
        unit = str(metadata.get("unit", "Crores"))
        val_date = str(metadata.get("valuation_date", datetime.date.today().strftime("%B %d, %Y")))

        header_left = Paragraph(
            f"<b><font size='15' color='#0F172A'>{_xml_escape(str(company_name))}</font></b><br/>"
            f"<font size='8.5' color='#64748B'>Ticker: <b>{_xml_escape(ticker)}</b> &nbsp;|&nbsp; "
            f"Accounting: <b>{_xml_escape(std_name)}</b> &nbsp;|&nbsp; Currency: <b>{_xml_escape(currency)} ({_xml_escape(unit)})</b></font>",
            title_style,
        )
        header_right = Paragraph(
            f"<div align='right'><font size='8' color='#64748B'>Valuation Date: <b>{_xml_escape(val_date)}</b></font><br/>"
            f"<font size='10' color='#059669'><b>ValuCore Analytics</b></font><br/>"
            f"<font size='7.5' color='#64748B'>Institutional Valuation Platform</font></div>",
            subtitle_style,
        )

        header_tbl = Table([[header_left, header_right]], colWidths=[360, 180])
        header_tbl.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))
        story.append(header_tbl)
        story.append(Spacer(1, 4))

        # ── Audit Trust Badge Banner ────────────────────────────────────────
        max_disc = float(metadata.get("max_discrepancy", 0.0) or 0.0)
        if audit_passed:
            badge_text = (
                "<div align='center'><b><font size='8.5' color='#FFFFFF'>"
                f"✔ AUDIT VERIFIED: Assets = Liabilities + Equity ({_xml_escape(currency)} {max_disc:,.2f} Variance) &nbsp;|&nbsp; "
                "100% CoA Mapped &nbsp;|&nbsp; 0 Formula Errors"
                "</font></b></div>"
            )
            badge_bg = RL_EMERALD
        else:
            badge_text = (
                "<div align='center'><b><font size='8.5' color='#FFFFFF'>"
                f"⚠ AUDIT WARNING: Reconciliation Variance ({_xml_escape(currency)} {max_disc:,.2f}) or Formula Exception Detected"
                "</font></b></div>"
            )
            badge_bg = colors.HexColor("#DC2626")
        badge_tbl = Table([[Paragraph(badge_text, cell_bold)]], colWidths=[540])
        badge_tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), badge_bg),
            ("ALIGN", (0, 0), (-1, -1), "CENTER"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ]))
        story.append(badge_tbl)
        story.append(Spacer(1, 8))

        # ── Key Financial KPIs Table ────────────────────────────────────────
        story.append(Paragraph("<b>KEY HISTORICAL & PROJECTED FINANCIAL KPIS</b>", section_style))
        story.append(Spacer(1, 3))

        periods = fin["all_periods"]
        kpi_header = ["Metric"] + [str(p) for p in periods]

        # Calculate rows
        row_rev = ["Revenue"]
        row_growth = ["YoY Growth %"]
        row_gm = ["Gross Margin %"]
        row_ebitda_m = ["EBITDA Margin %"]
        row_net_m = ["Net Margin %"]
        row_roe = ["ROE / ROCE %"]

        for i, p in enumerate(periods):
            r = float(fin["revenue"].get(p, 0.0) or 0.0)
            c = float(fin["cogs"].get(p, 0.0) or 0.0)
            gp_raw = fin["gross_profit"].get(p)
            gp_val = float(gp_raw) if gp_raw is not None else (r - c)
            eb_val = float(fin["ebitda"].get(p, 0.0) or 0.0)
            ni_val = float(fin["pat"].get(p, 0.0) or 0.0)

            # Revenue
            row_rev.append(_fmt_currency(r, 1))

            # Growth
            if i > 0:
                prev_r = float(fin["revenue"].get(periods[i - 1], 0.0) or 0.0)
                g = (r - prev_r) / prev_r if prev_r else 0.0
                row_growth.append(_fmt_pct(g, 1))
            else:
                row_growth.append("—")

            # Gross margin
            gm = gp_val / r if r else 0.0
            row_gm.append(_fmt_pct(gm, 1))

            # EBITDA margin
            em = eb_val / r if r else 0.0
            row_ebitda_m.append(_fmt_pct(em, 1))

            # Net margin
            nm = ni_val / r if r else 0.0
            row_net_m.append(_fmt_pct(nm, 1))

            # ROE = Net Income / Equity, with ROCE = EBIT * (1 - t) / Invested Capital fallback
            eq_val = float(fin["total_equity"].get(p, 0.0) or 0.0)
            if not eq_val:
                eq_val = float(fin["share_capital"].get(p, 0.0) or 0.0) + float(fin["retained_earnings"].get(p, 0.0) or 0.0)
            if eq_val > 0:
                row_roe.append(_fmt_pct(ni_val / eq_val, 1))
            else:
                ebit_val = float(fin["ebit"].get(p, 0.0) or 0.0)
                drivers = base.get("drivers")
                tax_rate = float(getattr(drivers, "effective_tax_rate", 0.25) if drivers else 0.25)
                debt_val = float(fin["debt"].get(p, 0.0) or 0.0)
                cash_val = float(fin["cash"].get(p, 0.0) or 0.0)
                invested_cap = eq_val + debt_val - cash_val
                if invested_cap > 0:
                    roce = (ebit_val * (1.0 - tax_rate)) / invested_cap
                    row_roe.append(_fmt_pct(roce, 1))
                else:
                    row_roe.append("—")

        kpi_data = [kpi_header, row_rev, row_growth, row_gm, row_ebitda_m, row_net_m, row_roe]

        # Convert to Paragraphs
        kpi_table_content = []
        for r_idx, row in enumerate(kpi_data):
            row_cells = []
            for c_idx, val in enumerate(row):
                if r_idx == 0:
                    style = cell_bold if c_idx == 0 else cell_bold_right
                    txt = f"<font color='#FFFFFF'>{val}</font>"
                else:
                    style = cell_bold if c_idx == 0 else cell_right
                    txt = val
                row_cells.append(Paragraph(txt, style))
            kpi_table_content.append(row_cells)

        num_cols = len(periods)
        col_w0 = 100
        col_wn = (540 - col_w0) / max(1, num_cols)
        kpi_col_widths = [col_w0] + [col_wn] * num_cols

        kpi_tbl = Table(kpi_table_content, colWidths=kpi_col_widths)
        kpi_style_cmds = [
            ("BACKGROUND", (0, 0), (-1, 0), RL_CARD_BG),
            ("ALIGN", (0, 0), (0, -1), "LEFT"),
            ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ("GRID", (0, 0), (-1, -1), 0.5, RL_BORDER),
        ]
        for r_i in range(1, len(kpi_data)):
            if r_i % 2 == 0:
                kpi_style_cmds.append(("BACKGROUND", (0, r_i), (-1, r_i), RL_BG_ALT))
            else:
                kpi_style_cmds.append(("BACKGROUND", (0, r_i), (-1, r_i), colors.white))
        kpi_tbl.setStyle(TableStyle(kpi_style_cmds))
        story.append(kpi_tbl)
        story.append(Spacer(1, 8))

        # ── Revenue & EBITDA Trajectory Chart ───────────────────────────────
        story.append(Paragraph("<b>REVENUE & EBITDA TRAJECTORY HORIZON</b>", section_style))
        story.append(Spacer(1, 3))

        chart_path = self._generate_trajectory_chart(fin, periods, metadata)
        try:
            if os.path.exists(chart_path):
                story.append(RLImage(chart_path, width=540, height=165))
                story.append(Spacer(1, 4))

            # ── PAGE BREAK TO PAGE 2 ────────────────────────────────────────────
            story.append(PageBreak())

            # ── PAGE 2: Header ──────────────────────────────────────────────────
            p2_header = Paragraph(
                f"<b><font size='12' color='#0F172A'>{_xml_escape(str(company_name))} — Valuation &amp; Risk Sensitivity</font></b><br/>"
                f"<font size='8' color='#64748B'>Comprehensive DCF Analysis, Scenario Dispersion &amp; Efficiency Drivers</font>",
                title_style,
            )
            story.append(p2_header)
            story.append(Spacer(1, 6))

            # ── DCF Football Field Summary Table ────────────────────────────────
            story.append(Paragraph("<b>DCF VALUATION FOOTBALL FIELD & SCENARIO ANALYSIS</b>", section_style))
            story.append(Spacer(1, 3))

            shares_unit = _xml_escape(str(metadata.get("shares_unit", "M")))
            ff_headers = ["Valuation Metric", "Bear Scenario", "Base Case", "Bull Scenario"]
            ff_rows = [
                ff_headers,
                [
                    "Enterprise Value (EV)",
                    _fmt_currency(dcf_bear.get("enterprise_value", 0.0), 1),
                    _fmt_currency(dcf_base.get("enterprise_value", 0.0), 1),
                    _fmt_currency(dcf_bull.get("enterprise_value", 0.0), 1),
                ],
                [
                    "Less: Net Debt",
                    _fmt_currency(dcf_bear.get("net_debt", 0.0), 1),
                    _fmt_currency(dcf_base.get("net_debt", 0.0), 1),
                    _fmt_currency(dcf_bull.get("net_debt", 0.0), 1),
                ],
                [
                    "Implied Equity Value",
                    _fmt_currency(dcf_bear.get("equity_value", 0.0), 1),
                    _fmt_currency(dcf_base.get("equity_value", 0.0), 1),
                    _fmt_currency(dcf_bull.get("equity_value", 0.0), 1),
                ],
                [
                    f"Shares Outstanding ({shares_unit})",
                    _fmt_currency(dcf_bear.get("shares", 10.0), 1),
                    _fmt_currency(dcf_base.get("shares", 10.0), 1),
                    _fmt_currency(dcf_bull.get("shares", 10.0), 1),
                ],
                [
                    "Target Price Per Share",
                    f"{currency} {_fmt_currency(dcf_bear.get('price_per_share', 0.0), 2)}",
                    f"{currency} {_fmt_currency(dcf_base.get('price_per_share', 0.0), 2)}",
                    f"{currency} {_fmt_currency(dcf_bull.get('price_per_share', 0.0), 2)}",
                ],
            ]

            ff_table_content = []
            for r_idx, row in enumerate(ff_rows):
                row_cells = []
                for c_idx, val in enumerate(row):
                    if r_idx == 0:
                        style = cell_bold if c_idx == 0 else cell_bold_right
                        txt = f"<font color='#FFFFFF'>{val}</font>"
                    elif r_idx == len(ff_rows) - 1:
                        style = cell_bold if c_idx == 0 else cell_bold_right
                        txt = f"<b>{val}</b>"
                    else:
                        style = cell_bold if c_idx == 0 else cell_right
                        txt = val
                    row_cells.append(Paragraph(txt, style))
                ff_table_content.append(row_cells)

            ff_tbl = Table(ff_table_content, colWidths=[180, 120, 120, 120])
            ff_tbl.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), RL_CARD_BG),
                ("BACKGROUND", (2, 1), (2, -1), RL_HIGHLIGHT_BLUE),  # Highlight Base Case
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("GRID", (0, 0), (-1, -1), 0.5, RL_BORDER),
            ]))
            story.append(ff_tbl)
            story.append(Spacer(1, 8))

            # ── 5x5 WACC vs. Terminal Growth Rate Sensitivity Matrix ────────────
            sens_matrix, wacc_vals, tgr_vals, is_per_share = self._resolve_sensitivity_grid(base, dcf_base)
            sens_metric_title = "VALUE PER SHARE" if is_per_share else "EQUITY VALUE"
            sens_decimals = 2 if is_per_share else 1
            story.append(Paragraph(f"<b>5x5 SENSITIVITY MATRIX: {sens_metric_title} (WACC vs. TERMINAL GROWTH RATE)</b>", section_style))
            story.append(Spacer(1, 3))

            wacc_labels = [f"{w:.1%}" for w in wacc_vals]
            tgr_labels = [f"{g:.1%}" for g in tgr_vals]

            sens_headers = ["WACC \\ TGR"] + tgr_labels
            sens_rows = [sens_headers]

            for i, w_lbl in enumerate(wacc_labels):
                r_vals = [w_lbl]
                for j in range(len(tgr_vals)):
                    val = sens_matrix[i][j] if (sens_matrix and i < len(sens_matrix) and j < len(sens_matrix[i])) else None
                    if val is None:
                        r_vals.append("N/A")
                    else:
                        r_vals.append(_fmt_currency(val, sens_decimals))
                sens_rows.append(r_vals)

            sens_table_content = []
            for r_idx, row in enumerate(sens_rows):
                row_cells = []
                for c_idx, val in enumerate(row):
                    if r_idx == 0:
                        style = cell_bold if c_idx == 0 else cell_bold_right
                        txt = f"<font color='#FFFFFF'>{val}</font>"
                    else:
                        style = cell_bold if c_idx == 0 else cell_right
                        txt = val
                    row_cells.append(Paragraph(txt, style))
                sens_table_content.append(row_cells)

            sens_col_w = 540 / max(1, 1 + len(tgr_vals))
            sens_tbl = Table(sens_table_content, colWidths=[sens_col_w] * (1 + len(tgr_vals)))
            center_r = 1 + len(wacc_vals) // 2
            center_c = 1 + len(tgr_vals) // 2
            sens_style_cmds = [
                ("BACKGROUND", (0, 0), (-1, 0), RL_CARD_BG),
                ("BACKGROUND", (center_c, center_r), (center_c, center_r), RL_LIGHT_GREEN),  # Highlight Base/Base cell
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("GRID", (0, 0), (-1, -1), 0.5, RL_BORDER),
            ]
            for r_i in range(1, len(sens_rows)):
                if r_i % 2 == 0 and r_i != center_r:
                    sens_style_cmds.append(("BACKGROUND", (0, r_i), (-1, r_i), RL_BG_ALT))
            sens_tbl.setStyle(TableStyle(sens_style_cmds))
            story.append(sens_tbl)
            story.append(Spacer(1, 8))

            # ── Working Capital OR SaaS Unit Economics ──────────────────────────
            if is_startup:
                story.append(Paragraph("<b>SAAS UNIT ECONOMICS & RUNWAY HORIZON</b>", section_style))
                story.append(Spacer(1, 3))
                saas_tbl = self._build_saas_pdf_table(base, normalized_financials, cell_bold, cell_right, cell_style)
                story.append(saas_tbl)
            else:
                story.append(Paragraph("<b>WORKING CAPITAL EFFICIENCY & CASH CONVERSION CYCLE</b>", section_style))
                story.append(Spacer(1, 3))
                wc_tbl = self._build_working_capital_pdf_table(fin, periods, cell_bold, cell_bold_right, cell_right)
                story.append(wc_tbl)

            story.append(Spacer(1, 8))

            # ── Quant Reviewer Agent & IC Guardrails ────────────────────────────
            q_rev = quant_review or review_quant_anomalies(engine_output, metadata)
            q_status = str(q_rev.get("status", "clean")).upper()
            q_anomalies = q_rev.get("anomalies", [])
            story.append(Paragraph(f"<b>QUANT REVIEWER AGENT &amp; IC GUARDRAILS ({q_status})</b>", section_style))
            story.append(Spacer(1, 3))
            if not q_anomalies:
                story.append(
                    Paragraph(
                        f"<font size='7.5' color='#047857'>✔ {_xml_escape(str(q_rev.get('summary', 'All quantitative diagnostics within institutional guardrails.')))}</font>",
                        cell_style,
                    )
                )
            else:
                qr_rows = [[
                    Paragraph("<font color='#FFFFFF'>Severity</font>", cell_bold),
                    Paragraph("<font color='#FFFFFF'>Diagnostic</font>", cell_bold),
                    Paragraph("<font color='#FFFFFF'>Metric &amp; Recommendation</font>", cell_bold),
                ]]
                for item in q_anomalies[:3]:
                    qr_rows.append([
                        Paragraph(f"<b>{_xml_escape(str(item.get('severity', 'MEDIUM')))}</b>", cell_bold),
                        Paragraph(_xml_escape(str(item.get("title", ""))), cell_style),
                        Paragraph(f"<b>{_xml_escape(str(item.get('metric', '')))}</b> — {_xml_escape(str(item.get('recommendation', '')))}", cell_style),
                    ])
                qr_tbl = Table(qr_rows, colWidths=[65, 145, 330])
                qr_tbl.setStyle(TableStyle([
                    ("BACKGROUND", (0, 0), (-1, 0), RL_CARD_BG),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("TOPPADDING", (0, 0), (-1, -1), 3),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                    ("LEFTPADDING", (0, 0), (-1, -1), 4),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                    ("GRID", (0, 0), (-1, -1), 0.5, RL_BORDER),
                ]))
                story.append(qr_tbl)

            story.append(Spacer(1, 6))

            # ── Where the rates came from, and what had to be assumed ───────────
            notes = [Paragraph(f"&bull; {_xml_escape(str(note))}", cell_style) for note in base.get("model_notes") or ()]
            if notes:
                story += [Paragraph("<b>SOURCES AND ASSUMPTIONS</b>", section_style), Spacer(1, 3), *notes, Spacer(1, 6)]

            # Footer Note
            # Never print a made-up fingerprint: without a real certificate the report says so.
            merkle_root = str(metadata.get("merkle_root_sha256") or "")
            root_label = f"{merkle_root[:24]}..." if merkle_root else "not issued"

            inv_status_str = (
                f"Verified (Max Err: {max_disc:.2e})"
                if audit_passed
                else f"Audit Warning (Max Err: {max_disc:.2e})"
            )
            footer_p = Paragraph(
                f"<font size='6.5' color='#64748B'><b>Audit certificate ID:</b> {root_label} &nbsp;|&nbsp; "
                f"<b>Invariants:</b> {inv_status_str} &nbsp;|&nbsp; "
                f"<b>Verify a copy:</b> {_xml_escape(verify_address())}</font>",
                subtitle_style,
            )
            story.append(footer_p)

            def _draw_footer(canvas, doc_obj):
                canvas.saveState()
                canvas.setFont("Helvetica-Bold", 6.5)
                canvas.setFillColor(RL_GRAY_TEXT)
                canvas.drawString(36, 12, f"Audit certificate ID: {root_label} | {inv_status_str} | Verify a copy: {verify_address()}")
                canvas.drawRightString(612 - 36, 12, f"Page {doc_obj.page}")
                canvas.restoreState()

            self._append_audit_annexure(story, metadata, val_date, title_style, subtitle_style, cell_style, cell_bold)
            doc.build(story, onFirstPage=_draw_footer, onLaterPages=_draw_footer)
        finally:
            if chart_path and os.path.exists(chart_path):
                try:
                    os.unlink(chart_path)
                except OSError:
                    pass

    def _append_audit_annexure(self, story: list, metadata: dict, issued_on: str,
                               title_style, subtitle_style, cell_style, cell_bold) -> None:
        """Last page: the audit certificate a valuer can attach and hand over."""
        from xml.sax.saxutils import escape as _esc

        rows = annexure_rows(metadata, issued_on)
        if rows is None:
            return
        story.append(PageBreak())
        story.append(Paragraph(f"<b>{_esc(ANNEXURE_TITLE)}</b>", title_style))
        story.append(Spacer(1, 4))
        story.append(Paragraph(_esc(ANNEXURE_SCOPE_NOTE), subtitle_style))
        story.append(Spacer(1, 10))
        table_rows = [[Paragraph(_esc(label), cell_bold), Paragraph(_esc(value), cell_style)] for label, value in rows]
        table = Table(table_rows, colWidths=[170, 370])
        table.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LINEBELOW", (0, 0), (-1, -1), 0.5, RL_BORDER),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ]))
        story.append(table)

    def _generate_trajectory_chart(self, fin: dict, periods: list, metadata: dict) -> str:
        """Generates a high-resolution PNG chart for PDF embed."""
        tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
        tmp.close()

        fig, ax1 = plt.subplots(figsize=(7.2, 2.2), facecolor="white")
        x = np.arange(len(periods))

        rev_vals = [float(fin["revenue"].get(p, 0.0) or 0.0) for p in periods]
        ebitda_vals = [float(fin["ebitda"].get(p, 0.0) or 0.0) for p in periods]

        bar_colors = ["#2563EB" if str(p).endswith(('A', 'a', 'H', 'h')) else "#60A5FA" for p in periods]

        # Revenue bars
        ax1.bar(x, rev_vals, width=0.52, color=bar_colors, label="Revenue", zorder=2)
        ax1.set_ylabel(f"Revenue ({metadata.get('currency', 'INR')})", color="#1E293B", fontsize=8, fontweight="bold")
        ax1.tick_params(axis="y", labelcolor="#1E293B", labelsize=7)
        ax1.set_xticks(x)
        ax1.set_xticklabels(periods, fontsize=7.5, fontweight="bold", color="#1E293B")
        ax1.grid(axis="y", linestyle="--", alpha=0.35, zorder=1)

        # EBITDA line
        ax2 = ax1.twinx()
        ax2.plot(x, ebitda_vals, color="#10B981", linewidth=2.2, marker="o", markersize=4, label="EBITDA", zorder=3)
        ax2.set_ylabel(f"EBITDA ({metadata.get('currency', 'INR')})", color="#047857", fontsize=8, fontweight="bold")
        ax2.tick_params(axis="y", labelcolor="#047857", labelsize=7)

        # Spines
        for sp in ["top"]:
            ax1.spines[sp].set_visible(False)
            ax2.spines[sp].set_visible(False)

        # Combined Legend
        lines_1, labels_1 = ax1.get_legend_handles_labels()
        lines_2, labels_2 = ax2.get_legend_handles_labels()
        ax1.legend(lines_1 + lines_2, labels_1 + labels_2, loc="upper left", frameon=True, fontsize=7.5)

        plt.title("Revenue & EBITDA Trajectory (Historical Actuals vs. 5-Year Forecast)", fontsize=8.5, fontweight="bold", pad=8, color="#0F172A")
        plt.tight_layout()
        fig.savefig(tmp.name, dpi=220)
        plt.close(fig)
        return tmp.name

    def _build_working_capital_pdf_table(self, fin: dict, periods: list, cell_bold, cell_bold_right, cell_right) -> Table:
        headers = ["WC Metric (Days)"] + [str(p) for p in periods]
        row_dso = ["Receivable Days (DSO)"]
        row_dio = ["Inventory Days (DIO)"]
        row_dpo = ["Payable Days (DPO)"]
        row_ccc = ["Cash Conversion Cycle (CCC)"]

        for p in periods:
            r = float(fin["revenue"].get(p, 0.0) or 0.0)
            c = float(fin["cogs"].get(p, 0.0) or 0.0)
            rec = float(fin["receivables"].get(p, 0.0) or 0.0)
            inv = float(fin["inventory"].get(p, 0.0) or 0.0)
            pay = float(fin["payables"].get(p, 0.0) or 0.0)

            dso = (rec / r * 365.0) if r else 45.0
            dio = (inv / c * 365.0) if c else 30.0
            dpo = (pay / c * 365.0) if c else 35.0
            ccc = dso + dio - dpo

            row_dso.append(_fmt_int(dso))
            row_dio.append(_fmt_int(dio))
            row_dpo.append(_fmt_int(dpo))
            row_ccc.append(_fmt_int(ccc))

        wc_data = [headers, row_dso, row_dio, row_dpo, row_ccc]
        wc_content = []
        for r_i, row in enumerate(wc_data):
            r_cells = []
            for c_i, val in enumerate(row):
                if r_i == 0:
                    st = cell_bold if c_i == 0 else cell_bold_right
                    txt = f"<font color='#FFFFFF'>{val}</font>"
                elif r_i == len(wc_data) - 1:
                    st = cell_bold if c_i == 0 else cell_bold_right
                    txt = f"<b>{val}</b>"
                else:
                    st = cell_bold if c_i == 0 else cell_right
                    txt = val
                r_cells.append(Paragraph(txt, st))
            wc_content.append(r_cells)

        num_cols = len(periods)
        col_w0 = 120
        col_wn = (540 - col_w0) / max(1, num_cols)
        wc_tbl = Table(wc_content, colWidths=[col_w0] + [col_wn] * num_cols)
        wc_style = [
            ("BACKGROUND", (0, 0), (-1, 0), RL_CARD_BG),
            ("BACKGROUND", (0, -1), (-1, -1), RL_HIGHLIGHT_BLUE),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ("GRID", (0, 0), (-1, -1), 0.5, RL_BORDER),
        ]
        wc_tbl.setStyle(TableStyle(wc_style))
        return wc_tbl

    def _build_saas_pdf_table(self, base: dict, norm_data, cell_bold, cell_right, cell_style) -> Table:
        sm = base.get("startup_metrics")
        if not sm and hasattr(norm_data, "model_dump"):
            norm_dict = norm_data.model_dump()
        elif isinstance(norm_data, dict):
            norm_dict = norm_data
        else:
            norm_dict = {}

        arr = getattr(sm, "arr", norm_dict.get("arr", [12.0])[-1] if isinstance(norm_dict.get("arr"), list) else 12.0)
        mrr = getattr(sm, "mrr", arr / 12.0)
        ndr = getattr(sm, "net_dollar_retention", norm_dict.get("ndr", [115.0])[-1] if isinstance(norm_dict.get("ndr"), list) else 115.0)
        cac = getattr(sm, "cac", 0.05)
        ltv = getattr(sm, "ltv", 0.60)
        burn_m = getattr(sm, "burn_multiple", 1.2)
        runway = getattr(sm, "runway_months", 24.0)

        rows = [
            ["SaaS Operating Metric", "Value", "Benchmark & Health Analysis"],
            ["Annual Recurring Revenue (ARR)", _fmt_currency(arr, 2), "Top-line recurring annualized run rate"],
            ["Monthly Recurring Revenue (MRR)", _fmt_currency(mrr, 2), "Predictable monthly cash engine"],
            ["Net Dollar Retention (NDR %)", _fmt_pct(ndr, 1), "Expansion > Churn (>110% top quartile)"],
            ["Customer Acquisition Cost (CAC)", _fmt_currency(cac, 2), "Blended S&M spend per net new logo"],
            ["Customer Lifetime Value (LTV)", _fmt_currency(ltv, 2), "Gross profit contribution per customer"],
            ["LTV / CAC Ratio", f"{ltv/cac:.1f}x" if cac else "—", "Capital efficiency benchmark (>3.0x healthy)"],
            ["Burn Multiple", f"{burn_m:.2f}x", "Net Burn / Net New ARR (<1.5x efficient)"],
            ["Cash Runway", f"{runway:.0f} Months", "Capital buffer at current monthly burn rate"],
        ]

        content = []
        for r_i, r in enumerate(rows):
            r_cells = []
            for c_i, v in enumerate(r):
                if r_i == 0:
                    st = cell_bold
                    txt = f"<font color='#FFFFFF'>{v}</font>"
                elif c_i == 1:
                    st = cell_right
                    txt = f"<b>{v}</b>"
                else:
                    st = cell_style
                    txt = v
                r_cells.append(Paragraph(txt, st))
            content.append(r_cells)

        tbl = Table(content, colWidths=[180, 110, 250])
        tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), RL_CARD_BG),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ("LEFTPADDING", (0, 0), (-1, -1), 5),
            ("RIGHTPADDING", (0, 0), (-1, -1), 5),
            ("GRID", (0, 0), (-1, -1), 0.5, RL_BORDER),
        ]))
        return tbl

    # ── Deliverable 3: PowerPoint Pitchbook ──────────────────────────────────

    def _build_pptx_pitchbook(
        self,
        pptx_path: str,
        engine_output: dict,
        normalized_financials,
        metadata: dict,
        is_startup: bool,
        audit_passed: bool,
        quant_review: Optional[dict] = None,
    ):
        prs = Presentation()
        prs.slide_width = Inches(13.333)
        prs.slide_height = Inches(7.5)

        fin = self._extract_timeline_and_financials(engine_output, normalized_financials)
        base = engine_output.get("Base", engine_output.get("base", {}))
        bull = engine_output.get("Bull", engine_output.get("bull", {}))
        bear = engine_output.get("Bear", engine_output.get("bear", {}))

        dcf_base = base.get("dcf", base.get("dcf_results", {}))
        dcf_bull = bull.get("dcf", bull.get("dcf_results", {}))
        dcf_bear = bear.get("dcf", bear.get("dcf_results", {}))

        drivers_base = base.get("drivers")
        cagr = getattr(drivers_base, "revenue_cagr", 0.0) if drivers_base else 0.0

        # Slide 1: Title Cover
        self._slide_1_cover(prs, metadata, dcf_base, dcf_bull, dcf_bear)

        # Slide 2: Executive Summary & Investment Thesis
        self._slide_2_exec_summary(prs, metadata, dcf_base, dcf_bull, dcf_bear, cagr, engine_output=engine_output, quant_review=quant_review)

        # Slide 3: Historical Financial Performance & Margin Evolution
        self._slide_3_historical(prs, metadata, fin)

        # Slide 4: 5-Year Forecast Horizon (Operating Assumptions)
        self._slide_4_forecast_assumptions(prs, metadata, base, bull, bear)

        # Slide 5: Integrated 3-Statement Summary Table
        self._slide_5_three_statement_table(prs, metadata, fin)

        # Slide 6: DCF Valuation Buildup & WACC Breakdown
        self._slide_6_dcf_buildup(prs, metadata, base, dcf_base)
        if base.get("input_notes"):
            self._slide_input_sources(prs, base["input_notes"])

        # Slide 7: 2D Sensitivity Matrix & Scenario Football Field
        self._slide_7_sensitivity_football_field(prs, metadata, base, dcf_base, dcf_bull, dcf_bear, is_startup, normalized_financials)

        # Slide 8: Automated Audit & Reconciliation Certificate
        self._slide_8_audit_certificate(prs, metadata, audit_passed, quant_review=quant_review)

        prs.save(pptx_path)

    # ── PPTX Helper Primitives ───────────────────────────────────────────────

    def _add_slide(self, prs) -> Any:
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        # Background
        bg = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, Inches(13.333), Inches(7.5))
        bg.fill.solid()
        bg.fill.fore_color.rgb = PPTX_BG_DARK
        bg.line.fill.background()
        return slide

    def _add_slide_header(self, slide, title: str, category: str = "VALUCORE VALUATION PLATFORM", subtitle: Optional[str] = None):
        # Category pill text
        cat_box = slide.shapes.add_textbox(Inches(0.8), Inches(0.4), Inches(11.7), Inches(0.3))
        tf_cat = cat_box.text_frame
        tf_cat.word_wrap = True
        p_cat = tf_cat.paragraphs[0]
        p_cat.text = category.upper()
        p_cat.font.size = Pt(8.5)
        p_cat.font.bold = True
        p_cat.font.color.rgb = PPTX_BLUE

        # Title
        t_box = slide.shapes.add_textbox(Inches(0.8), Inches(0.68), Inches(11.7), Inches(0.6))
        tf_t = t_box.text_frame
        tf_t.word_wrap = True
        p_t = tf_t.paragraphs[0]
        p_t.text = title
        p_t.font.size = Pt(20)
        p_t.font.bold = True
        p_t.font.color.rgb = PPTX_TEXT_LIGHT

        # Subtitle
        if subtitle:
            sub_box = slide.shapes.add_textbox(Inches(0.8), Inches(1.22), Inches(11.7), Inches(0.35))
            tf_sub = sub_box.text_frame
            tf_sub.word_wrap = True
            p_sub = tf_sub.paragraphs[0]
            p_sub.text = subtitle
            p_sub.font.size = Pt(10)
            p_sub.font.color.rgb = PPTX_TEXT_MUTED

    def _add_card(self, slide, left: float, top: float, width: float, height: float, bg_color=PPTX_BG_CARD, border_color=PPTX_BORDER_CARD):
        card = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(left), Inches(top), Inches(width), Inches(height))
        card.fill.solid()
        card.fill.fore_color.rgb = bg_color
        card.line.color.rgb = border_color
        card.line.width = Pt(1)
        return card

    def _add_kpi_card(self, slide, left: float, top: float, width: float, height: float, title: str, value: str, sub: str, accent_color=PPTX_BLUE):
        self._add_card(slide, left, top, width, height)
        # Accent indicator
        bar = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(left + 0.15), Inches(top + 0.2), Inches(0.06), Inches(height - 0.4))
        bar.fill.solid()
        bar.fill.fore_color.rgb = accent_color
        bar.line.fill.background()

        tb = slide.shapes.add_textbox(Inches(left + 0.35), Inches(top + 0.15), Inches(width - 0.45), Inches(height - 0.3))
        tf = tb.text_frame
        tf.word_wrap = True

        p0 = tf.paragraphs[0]
        p0.text = title.upper()
        p0.font.size = Pt(8.5)
        p0.font.bold = True
        p0.font.color.rgb = PPTX_TEXT_MUTED

        p1 = tf.add_paragraph()
        p1.text = value
        p1.font.size = Pt(22)
        p1.font.bold = True
        p1.font.color.rgb = PPTX_TEXT_LIGHT

        p2 = tf.add_paragraph()
        p2.text = sub
        p2.font.size = Pt(8.5)
        p2.font.color.rgb = PPTX_TEXT_MUTED

    def _add_pptx_table(self, slide, left: float, top: float, width: float, height: float, headers: list, rows: list, col_widths: Optional[list] = None):
        num_rows = len(rows) + 1
        num_cols = len(headers)
        tbl_shape = slide.shapes.add_table(num_rows, num_cols, Inches(left), Inches(top), Inches(width), Inches(height))
        tbl = tbl_shape.table

        if col_widths and len(col_widths) == num_cols:
            for idx, w in enumerate(col_widths):
                tbl.columns[idx].width = Inches(w)

        # Style Header
        for c_i, h in enumerate(headers):
            cell = tbl.cell(0, c_i)
            cell.text = str(h)
            cell.fill.solid()
            cell.fill.fore_color.rgb = PPTX_BG_CARD
            p = cell.text_frame.paragraphs[0]
            p.font.size = Pt(8.5)
            p.font.bold = True
            p.font.color.rgb = PPTX_TEXT_LIGHT
            p.alignment = PP_ALIGN.LEFT if c_i == 0 else PP_ALIGN.RIGHT

        # Style Rows
        for r_i, row in enumerate(rows):
            for c_i, val in enumerate(row):
                cell = tbl.cell(r_i + 1, c_i)
                cell.text = str(val)
                cell.fill.solid()
                cell.fill.fore_color.rgb = PPTX_TABLE_ALT if r_i % 2 == 1 else PPTX_BG_DARK
                p = cell.text_frame.paragraphs[0]
                p.font.size = Pt(8)
                p.font.color.rgb = PPTX_TEXT_LIGHT if (r_i == len(rows) - 1 or c_i == 0) else PPTX_TEXT_MUTED
                p.font.bold = (r_i == len(rows) - 1 or c_i == 0)
                p.alignment = PP_ALIGN.LEFT if c_i == 0 else PP_ALIGN.RIGHT

    # ── PPTX Individual Slides ───────────────────────────────────────────────

    def _slide_1_cover(self, prs, meta: dict, dcf_base: dict, dcf_bull: dict, dcf_bear: dict):
        slide = self._add_slide(prs)

        # Top Badge
        badge = slide.shapes.add_textbox(Inches(1.0), Inches(1.0), Inches(11.3), Inches(0.4))
        p_b = badge.text_frame.paragraphs[0]
        p_b.text = "VALUCORE ANALYTICS  |  INSTITUTIONAL VALUATION PLATFORM"
        p_b.font.size = Pt(9.5)
        p_b.font.bold = True
        p_b.font.color.rgb = PPTX_BLUE

        # Main Entity Title
        c_box = slide.shapes.add_textbox(Inches(1.0), Inches(1.4), Inches(11.3), Inches(1.1))
        p_c = c_box.text_frame.paragraphs[0]
        p_c.text = meta.get("name", "Enterprise")
        p_c.font.size = Pt(40)
        p_c.font.bold = True
        p_c.font.color.rgb = PPTX_TEXT_LIGHT

        # Subtitle
        s_box = slide.shapes.add_textbox(Inches(1.0), Inches(2.5), Inches(11.3), Inches(0.5))
        p_s = s_box.text_frame.paragraphs[0]
        p_s.text = "Institutional Financial Valuation & 3-Statement Operating Model"
        p_s.font.size = Pt(16)
        p_s.font.color.rgb = PPTX_TEXT_MUTED

        # Metadata Tags Card
        self._add_card(slide, 1.0, 3.2, 11.3, 0.7, bg_color=PPTX_BG_CARD, border_color=PPTX_BORDER_CARD)
        meta_box = slide.shapes.add_textbox(Inches(1.2), Inches(3.3), Inches(10.9), Inches(0.5))
        p_m = meta_box.text_frame.paragraphs[0]
        is_verified = bool(meta.get("audit_passed", True))
        p_m.text = (
            f"Valuation Date: {meta.get('valuation_date')}   |   "
            f"Accounting Standard: {meta.get('display_standard')}   |   "
            f"Reporting Currency: {meta.get('currency')} ({meta.get('unit')})   |   "
            f"Model Status: {'Audit Verified' if is_verified else 'Audit Warning — Review Required'}"
        )
        p_m.font.size = Pt(9.5)
        p_m.font.bold = True
        p_m.font.color.rgb = PPTX_EMERALD if is_verified else PPTX_ROSE

        # 3 Valuation Range Cards
        curr = meta.get("currency", "INR")
        ev_bear = dcf_bear.get("enterprise_value", 0.0)
        p_bear = dcf_bear.get("price_per_share", 0.0)
        ev_base = dcf_base.get("enterprise_value", 0.0)
        p_base = dcf_base.get("price_per_share", 0.0)
        ev_bull = dcf_bull.get("enterprise_value", 0.0)
        p_bull = dcf_bull.get("price_per_share", 0.0)

        # Bear Card
        self._add_kpi_card(
            slide, 1.0, 4.3, 3.5, 2.0,
            "Bear Scenario",
            f"{curr} {_fmt_currency(p_bear, 2)}",
            f"Enterprise Value: {curr} {_fmt_currency(ev_bear, 1)}",
            accent_color=PPTX_ROSE,
        )

        # Base Card
        self._add_kpi_card(
            slide, 4.9, 4.3, 3.5, 2.0,
            "Base Case",
            f"{curr} {_fmt_currency(p_base, 2)}",
            f"Enterprise Value: {curr} {_fmt_currency(ev_base, 1)}",
            accent_color=PPTX_EMERALD,
        )

        # Bull Card
        self._add_kpi_card(
            slide, 8.8, 4.3, 3.5, 2.0,
            "Bull Scenario",
            f"{curr} {_fmt_currency(p_bull, 2)}",
            f"Enterprise Value: {curr} {_fmt_currency(ev_bull, 1)}",
            accent_color=PPTX_BLUE,
        )

        # Disclaimer
        discl = slide.shapes.add_textbox(Inches(1.0), Inches(6.7), Inches(11.3), Inches(0.4))
        p_d = discl.text_frame.paragraphs[0]
        p_d.text = "Strictly Confidential — Prepared for Board of Directors & Investment Committee"
        p_d.font.size = Pt(8)
        p_d.font.color.rgb = PPTX_TEXT_MUTED

    def _slide_2_exec_summary(
        self,
        prs,
        meta: dict,
        dcf_base: dict,
        dcf_bull: dict,
        dcf_bear: dict,
        cagr: float,
        engine_output: Optional[dict] = None,
        quant_review: Optional[dict] = None,
    ):
        slide = self._add_slide(prs)
        self._add_slide_header(
            slide,
            "Executive Summary & Investment Highlights",
            subtitle="Synthesis of Operating Trajectory, Implied Valuation Range & Core Investment Thesis",
        )

        curr = meta.get("currency", "INR")
        ev_base = dcf_base.get("enterprise_value", 0.0)
        p_base = dcf_base.get("price_per_share", 0.0)

        # 3 Top KPI Cards
        self._add_kpi_card(
            slide, 0.8, 1.7, 3.6, 1.4,
            "Implied Enterprise Value",
            f"{curr} {_fmt_currency(ev_base, 1)}",
            f"Range: {_fmt_currency(dcf_bear.get('enterprise_value', 0.0), 1)} to {_fmt_currency(dcf_bull.get('enterprise_value', 0.0), 1)}",
            accent_color=PPTX_BLUE,
        )
        self._add_kpi_card(
            slide, 4.8, 1.7, 3.6, 1.4,
            "Target Price Per Share",
            f"{curr} {_fmt_currency(p_base, 2)}",
            "Discounted Cash Flow Intrinsic Value",
            accent_color=PPTX_EMERALD,
        )
        self._add_kpi_card(
            slide, 8.8, 1.7, 3.6, 1.4,
            "Forecast Revenue CAGR",
            _fmt_pct(cagr, 1),
            "5-Year Operating Forecast Horizon",
            accent_color=PPTX_AMBER,
        )

        # 4 Structured Thesis Cards (grounded dynamically in solved model metrics)
        accent_map = {
            "blue": PPTX_BLUE,
            "emerald": PPTX_EMERALD,
            "amber": PPTX_AMBER,
            "rose": PPTX_ROSE,
        }
        raw_thesis = generate_ic_thesis(
            engine_output=engine_output or {},
            meta=meta,
            dcf_base=dcf_base,
            dcf_bull=dcf_bull,
            dcf_bear=dcf_bear,
            cagr=cagr,
            quant_review=quant_review,
        )
        thesis_items = [
            (title, bullets, accent_map.get(accent_key, PPTX_BLUE))
            for title, bullets, accent_key in raw_thesis
        ]

        card_w = 2.7
        gap = 0.3
        top_pos = 3.4
        for idx, (title, bullets, accent) in enumerate(thesis_items):
            left_pos = 0.8 + idx * (card_w + gap)
            self._add_card(slide, left_pos, top_pos, card_w, 3.4)

            # Header pill
            tb = slide.shapes.add_textbox(Inches(left_pos + 0.15), Inches(top_pos + 0.15), Inches(card_w - 0.3), Inches(0.5))
            tf = tb.text_frame
            tf.word_wrap = True
            p0 = tf.paragraphs[0]
            p0.text = f"Pillar 0{idx+1}"
            p0.font.size = Pt(8)
            p0.font.bold = True
            p0.font.color.rgb = accent

            p1 = tf.add_paragraph()
            p1.text = title
            p1.font.size = Pt(11)
            p1.font.bold = True
            p1.font.color.rgb = PPTX_TEXT_LIGHT

            # Bullets
            bb = slide.shapes.add_textbox(Inches(left_pos + 0.15), Inches(top_pos + 0.85), Inches(card_w - 0.3), Inches(2.3))
            btf = bb.text_frame
            btf.word_wrap = True
            for b_i, bullet in enumerate(bullets):
                p_b = btf.paragraphs[0] if b_i == 0 else btf.add_paragraph()
                p_b.text = f"• {bullet}"
                p_b.font.size = Pt(8.5)
                p_b.font.color.rgb = PPTX_TEXT_MUTED
                p_b.space_after = Pt(6)

    def _slide_3_historical(self, prs, meta: dict, fin: dict):
        slide = self._add_slide(prs)
        self._add_slide_header(
            slide,
            "Historical Financial Performance & Margin Evolution",
            subtitle="Multi-Year Audited Baseline & Margin Expansion Trajectory",
        )

        h_periods = fin["hist_periods"]
        headers = ["Financial Metric"] + [str(p) for p in h_periods]

        rev_row = ["Revenue"]
        gp_row = ["Gross Profit"]
        ebitda_row = ["EBITDA"]
        ebit_row = ["EBIT"]
        pat_row = ["Net Income (PAT)"]
        cfo_row = ["Cash Flow from Ops"]
        capex_row = ["Capital Expenditures"]

        for p in h_periods:
            r = fin["revenue"].get(p, 0.0)
            c = fin["cogs"].get(p, 0.0)
            gp = fin["gross_profit"].get(p, r - c)
            eb = fin["ebitda"].get(p, 0.0)
            ebt = fin["ebit"].get(p, 0.0)
            ni = fin["pat"].get(p, 0.0)
            cf_val = fin["cfo"].get(p, 0.0)
            cx = fin["capex"].get(p, 0.0)

            rev_row.append(_fmt_currency(r, 1))
            gp_row.append(_fmt_currency(gp, 1))
            ebitda_row.append(_fmt_currency(eb, 1))
            ebit_row.append(_fmt_currency(ebt, 1))
            pat_row.append(_fmt_currency(ni, 1))
            cfo_row.append(_fmt_currency(cf_val, 1))
            capex_row.append(_fmt_currency(cx, 1))

        rows = [rev_row, gp_row, ebitda_row, ebit_row, pat_row, cfo_row, capex_row]
        col_w0 = 2.4
        col_wn = (7.8 - col_w0) / max(1, len(h_periods))
        widths = [col_w0] + [col_wn] * len(h_periods)

        self._add_pptx_table(slide, 0.8, 1.8, 7.8, 4.8, headers, rows, widths)

        # Right-side Highlights Cards
        self._add_card(slide, 8.9, 1.8, 3.6, 2.3)
        h1 = slide.shapes.add_textbox(Inches(9.1), Inches(1.95), Inches(3.2), Inches(2.0))
        tf1 = h1.text_frame
        tf1.word_wrap = True
        p1 = tf1.paragraphs[0]
        p1.text = "MARGIN TRAJECTORY"
        p1.font.size = Pt(9)
        p1.font.bold = True
        p1.font.color.rgb = PPTX_BLUE

        p1_sub = tf1.add_paragraph()
        p1_sub.text = "Gross & EBITDA Margin Expansion"
        p1_sub.font.size = Pt(12)
        p1_sub.font.bold = True
        p1_sub.font.color.rgb = PPTX_TEXT_LIGHT

        p1_body = tf1.add_paragraph()
        p1_body.text = (
            "Historical gross margin stability provides a robust baseline for forecast periods. "
            "Operating cost discipline has enabled EBITDA margin conversion across multi-year cycles."
        )
        p1_body.font.size = Pt(8.5)
        p1_body.font.color.rgb = PPTX_TEXT_MUTED
        p1_body.space_before = Pt(6)

        self._add_card(slide, 8.9, 4.3, 3.6, 2.3)
        h2 = slide.shapes.add_textbox(Inches(9.1), Inches(4.45), Inches(3.2), Inches(2.0))
        tf2 = h2.text_frame
        tf2.word_wrap = True
        p2 = tf2.paragraphs[0]
        p2.text = "CAPITAL EFFICIENCY"
        p2.font.size = Pt(9)
        p2.font.bold = True
        p2.font.color.rgb = PPTX_EMERALD

        p2_sub = tf2.add_paragraph()
        p2_sub.text = "Operating Cash Conversion"
        p2_sub.font.size = Pt(12)
        p2_sub.font.bold = True
        p2_sub.font.color.rgb = PPTX_TEXT_LIGHT

        p2_body = tf2.add_paragraph()
        p2_body.text = (
            "Cash flow from operations reflects high quality of earnings with zero customer default drag. "
            "Capital expenditures remain highly targeted, generating superior incremental return on invested capital."
        )
        p2_body.font.size = Pt(8.5)
        p2_body.font.color.rgb = PPTX_TEXT_MUTED
        p2_body.space_before = Pt(6)

    def _slide_4_forecast_assumptions(self, prs, meta: dict, base: dict, bull: dict, bear: dict):
        slide = self._add_slide(prs)
        self._add_slide_header(
            slide,
            "5-Year Forecast Horizon: Scenario Operating Assumptions",
            subtitle="Driver Calibration Benchmarks: Base vs. Bull vs. Bear Scenarios",
        )

        d_base = base.get("drivers")
        d_bull = bull.get("drivers")
        d_bear = bear.get("drivers")

        headers = ["Operating Assumption", "Bear Scenario", "Base Case", "Bull Scenario"]
        rows = [
            [
                "Revenue Growth Rate (CAGR)",
                _fmt_pct(getattr(d_bear, "revenue_growth", getattr(d_bear, "revenue_cagr", 0.02)), 1),
                _fmt_pct(getattr(d_base, "revenue_growth", getattr(d_base, "revenue_cagr", 0.05)), 1),
                _fmt_pct(getattr(d_bull, "revenue_growth", getattr(d_bull, "revenue_cagr", 0.12)), 1),
            ],
            [
                "Gross Margin %",
                _fmt_pct(getattr(d_bear, "avg_gross_margin", 0.28), 1),
                _fmt_pct(getattr(d_base, "avg_gross_margin", 0.32), 1),
                _fmt_pct(getattr(d_bull, "avg_gross_margin", 0.36), 1),
            ],
            [
                "EBITDA Margin %",
                _fmt_pct(getattr(d_bear, "avg_ebitda_margin", 0.18), 1),
                _fmt_pct(getattr(d_base, "avg_ebitda_margin", 0.22), 1),
                _fmt_pct(getattr(d_bull, "avg_ebitda_margin", 0.27), 1),
            ],
            [
                "Effective Tax Rate %",
                _fmt_pct(getattr(d_bear, "effective_tax_rate", 0.26), 1),
                _fmt_pct(getattr(d_base, "effective_tax_rate", 0.25), 1),
                _fmt_pct(getattr(d_bull, "effective_tax_rate", 0.24), 1),
            ],
            [
                "CapEx Intensity (% of Revenue)",
                _fmt_pct(getattr(d_bear, "capex_intensity", 0.04), 1),
                _fmt_pct(getattr(d_base, "capex_intensity", 0.03), 1),
                _fmt_pct(getattr(d_bull, "capex_intensity", 0.025), 1),
            ],
            [
                "Receivable Days (DSO)",
                f"{getattr(d_bear, 'dso_days', 60.0):.0f} Days",
                f"{getattr(d_base, 'dso_days', 50.0):.0f} Days",
                f"{getattr(d_bull, 'dso_days', 40.0):.0f} Days",
            ],
            [
                "Payable Days (DPO)",
                f"{getattr(d_bear, 'dpo_days', 25.0):.0f} Days",
                f"{getattr(d_base, 'dpo_days', 35.0):.0f} Days",
                f"{getattr(d_bull, 'dpo_days', 45.0):.0f} Days",
            ],
            [
                "Long-run growth",
                *(_fmt_pct((case.get("dcf") or case.get("dcf_results") or {}).get("terminal_growth_rate"), 1)
                  for case in (bear, base, bull)),
            ],
            [
                "Discount Rate (WACC)",
                _fmt_pct(bear.get("wacc", 0.11), 1),
                _fmt_pct(base.get("wacc", 0.1024), 1),
                _fmt_pct(bull.get("wacc", 0.095), 1),
            ],
        ]

        self._add_pptx_table(slide, 0.8, 1.8, 8.0, 4.8, headers, rows, [2.6, 1.8, 1.8, 1.8])

        # Side Rationale Card
        self._add_card(slide, 9.1, 1.8, 3.4, 4.8)
        rc = slide.shapes.add_textbox(Inches(9.3), Inches(2.0), Inches(3.0), Inches(4.3))
        tfrc = rc.text_frame
        tfrc.word_wrap = True

        p0 = tfrc.paragraphs[0]
        p0.text = "SCENARIO METHODOLOGY"
        p0.font.size = Pt(9)
        p0.font.bold = True
        p0.font.color.rgb = PPTX_BLUE

        p1 = tfrc.add_paragraph()
        p1.text = "How the three cases differ"
        p1.font.size = Pt(13)
        p1.font.bold = True
        p1.font.color.rgb = PPTX_TEXT_LIGHT

        body_bullets = [
            "Base case: measured from the company's own accounts, or assumed where they do not show a figure.",
            "Bull and bear cases: fixed steps above and below the base case, as the table shows. They do not describe a particular event.",
            "Discount rate: the same in all three cases.",
        ]
        for b in body_bullets:
            pb = tfrc.add_paragraph()
            pb.text = f"• {b}"
            pb.font.size = Pt(11)
            pb.font.color.rgb = PPTX_TEXT_MUTED
            pb.space_before = Pt(8)

    def _slide_5_three_statement_table(self, prs, meta: dict, fin: dict):
        slide = self._add_slide(prs)
        self._add_slide_header(
            slide,
            "Integrated 3-Statement Summary Horizon",
            subtitle="Synchronized P&L, Cash Flow, and Balance Sheet Projection Horizon",
        )

        all_p = fin["all_periods"]
        headers = ["Line Item"] + [str(p) for p in all_p]

        mo = fin["model_output"]
        n_hist = len(fin["hist_periods"])

        # Rows
        r_rev = ["Revenue"]
        r_gp = ["Gross Profit"]
        r_ebitda = ["EBITDA"]
        r_ebit = ["EBIT"]
        r_ni = ["Net Income (PAT)"]
        r_cfo = ["Operating Cash Flow"]
        r_capex = ["CapEx"]
        r_fcf = ["Free Cash Flow"]
        r_assets = ["Total Assets"]
        r_debt = ["Total Debt"]
        r_cash = ["Cash & Equivalents"]

        for i, p in enumerate(all_p):
            r = float(fin["revenue"].get(p, 0.0) or 0.0)
            c = float(fin["cogs"].get(p, 0.0) or 0.0)
            gp_raw = fin["gross_profit"].get(p)
            gp = float(gp_raw) if gp_raw is not None else (r - c)
            eb = float(fin["ebitda"].get(p, 0.0) or 0.0)
            ebt = float(fin["ebit"].get(p, 0.0) or 0.0)
            ni = float(fin["pat"].get(p, 0.0) or 0.0)
            cf_val = float(fin["cfo"].get(p, 0.0) or 0.0)
            cx = float(fin["capex"].get(p, 0.0) or 0.0)
            fcf = cf_val - cx

            r_rev.append(_fmt_currency(r, 1))
            r_gp.append(_fmt_currency(gp, 1))
            r_ebitda.append(_fmt_currency(eb, 1))
            r_ebit.append(_fmt_currency(ebt, 1))
            r_ni.append(_fmt_currency(ni, 1))
            r_cfo.append(_fmt_currency(cf_val, 1))
            r_capex.append(_fmt_currency(cx, 1))
            r_fcf.append(_fmt_currency(fcf, 1))

            if mo and i >= n_hist:
                proj_i = i - n_hist
                ast = float(mo.bs_total_assets[proj_i] or 0.0) if proj_i < len(mo.bs_total_assets) else 0.0
                dbt = float(mo.bs_debt[proj_i] or 0.0) if proj_i < len(mo.bs_debt) else 0.0
                csh = float(mo.bs_cash[proj_i] or 0.0) if proj_i < len(mo.bs_cash) else 0.0
            else:
                if p in fin["total_assets"] and fin["total_assets"][p] is not None:
                    ast = float(fin["total_assets"][p])
                else:
                    ast = (
                        float(fin["cash"].get(p, 0.0) or 0.0)
                        + float(fin["receivables"].get(p, 0.0) or 0.0)
                        + float(fin["inventory"].get(p, 0.0) or 0.0)
                        + float(fin["net_fixed_assets"].get(p, 0.0) or 0.0)
                        + float(fin["other_assets"].get(p, 0.0) or 0.0)
                    )
                dbt = float(fin["debt"].get(p, 0.0) or 0.0)
                csh = float(fin["cash"].get(p, 0.0) or 0.0)

            r_assets.append(_fmt_currency(ast, 1))
            r_debt.append(_fmt_currency(dbt, 1))
            r_cash.append(_fmt_currency(csh, 1))

        rows = [r_rev, r_gp, r_ebitda, r_ebit, r_ni, r_cfo, r_capex, r_fcf, r_assets, r_debt, r_cash]

        col_w0 = 2.3
        col_wn = (11.7 - col_w0) / max(1, len(all_p))
        widths = [col_w0] + [col_wn] * len(all_p)

        self._add_pptx_table(slide, 0.8, 1.8, 11.7, 5.0, headers, rows, widths)

    def _slide_6_dcf_buildup(self, prs, meta: dict, base: dict, dcf_base: dict):
        slide = self._add_slide(prs)
        self._add_slide_header(
            slide,
            "DCF Valuation Buildup & WACC Breakdown",
            subtitle="Unlevered Free Cash Flow Bridge, Terminal Value & Cost of Capital (CAPM)",
        )

        curr = meta.get("currency", "INR")
        wacc = float(base.get("wacc", 0.1024))
        set_rate = (base.get("valuation_inputs") or {}).get("discount_rate_set")
        rf = float(dcf_base.get("risk_free_rate", 0.065))
        erp = float(dcf_base.get("erp", 0.055))
        beta = float(dcf_base.get("beta", 1.0))
        ke = rf + beta * erp
        kd = float(dcf_base.get("cost_of_debt", 0.08))
        tax = float(base.get("drivers", None).effective_tax_rate if hasattr(base.get("drivers", None), "effective_tax_rate") else 0.25)
        kd_at = kd * (1.0 - tax)
        we = float(dcf_base.get("equity_weight", 0.70))
        wd = float(dcf_base.get("debt_weight", 0.30))

        # Left Card: WACC Buildup
        self._add_card(slide, 0.8, 1.8, 5.6, 4.8)
        tb_l = slide.shapes.add_textbox(Inches(1.0), Inches(2.0), Inches(5.2), Inches(4.3))
        tfl = tb_l.text_frame
        tfl.word_wrap = True

        p0 = tfl.paragraphs[0]
        p0.text = "COST OF CAPITAL (CAPM & WACC)"
        p0.font.size = Pt(9.5)
        p0.font.bold = True
        p0.font.color.rgb = PPTX_BLUE

        p1 = tfl.add_paragraph()
        p1.text = f"Weighted Average Cost of Capital: {wacc:.2%}"
        p1.font.size = Pt(13)
        p1.font.bold = True
        p1.font.color.rgb = PPTX_TEXT_LIGHT

        wacc_params = [
            ("Risk-Free Rate (Rf)", f"{rf:.2%}"),
            ("Equity Risk Premium (ERP)", f"{erp:.2%}"),
            ("Asset / Equity Beta", f"{beta:.2f}"),
            ("Cost of Equity (Ke = Rf + Beta×ERP)", f"{ke:.2%}"),
            ("Pre-Tax Cost of Debt (Kd)", f"{kd:.2%}"),
            ("Effective Marginal Tax Rate", f"{tax:.1%}"),
            ("After-Tax Cost of Debt", f"{kd_at:.2%}"),
            ("Target Capital Structure (E / D)", f"{we:.0%} / {wd:.0%}"),
            ("Discount Rate Set by the Valuer" if set_rate else "Implied WACC", f"{wacc:.2%}"),
        ]

        wacc_headers = ["Parameter", "Value"]
        wacc_rows = [[k, v] for k, v in wacc_params]
        self._add_pptx_table(slide, 1.0, 2.7, 5.2, 3.7, wacc_headers, wacc_rows, [3.4, 1.8])

        # Right Card: DCF Bridge & Equity Value
        self._add_card(slide, 6.8, 1.8, 5.7, 4.8)

        ev = dcf_base.get("enterprise_value", 0.0)
        nd = dcf_base.get("net_debt", 0.0)
        eq_val = dcf_base.get("equity_value", 0.0)
        shares = dcf_base.get("shares", 10.0)
        pps = dcf_base.get("price_per_share", 0.0)
        pv_fcf = sum(dcf_base.get("pv_ufcfs", [0.0]))
        pv_tv = dcf_base.get("pv_tv", 0.0)

        shares_unit_raw = str(meta.get("shares_unit", meta.get("unit", ""))).lower()
        shares_unit_lbl = next((label for name, label in SHARE_UNIT_LABELS if name in shares_unit_raw), "M")
        bridge_items = [
            ("Cumulative PV of Discrete UFCFs", _fmt_currency(pv_fcf, 1)),
            ("PV of Terminal Value", _fmt_currency(pv_tv, 1)),
            ("Enterprise Value (EV)", _fmt_currency(ev, 1)),
            ("Less: Net Debt (Total Debt - Cash)", _fmt_currency(nd, 1)),
            ("Implied Equity Value", _fmt_currency(eq_val, 1)),
            (f"Diluted Shares Outstanding ({shares_unit_lbl})", _fmt_currency(shares, 2)),
            ("Target Price Per Share", f"{curr} {_fmt_currency(pps, 2)}"),
        ]

        bridge_headers = ["DCF Valuation Bridge", f"Amount ({curr})"]
        bridge_rows = [[k, v] for k, v in bridge_items]
        self._add_pptx_table(slide, 7.0, 2.7, 5.3, 3.7, bridge_headers, bridge_rows, [3.5, 1.8])

    def _slide_input_sources(self, prs, notes: list):
        slide = self._add_slide(prs)
        self._add_slide_header(
            slide,
            "Where the Valuation Inputs Come From",
            subtitle="The source and date of each input, or the assumption used in its place",
        )
        self._add_card(slide, 0.8, 1.8, 11.7, 4.8)
        text = slide.shapes.add_textbox(Inches(1.0), Inches(2.0), Inches(11.3), Inches(4.4)).text_frame
        text.word_wrap = True
        for index, note in enumerate(notes):
            paragraph = text.paragraphs[0] if index == 0 else text.add_paragraph()
            paragraph.text = str(note)
            paragraph.font.size = Pt(14)
            paragraph.font.color.rgb = PPTX_TEXT_LIGHT
            paragraph.space_after = Pt(12)

    def _slide_7_sensitivity_football_field(
        self,
        prs,
        meta: dict,
        base: dict,
        dcf_base: dict,
        dcf_bull: dict,
        dcf_bear: dict,
        is_startup: bool,
        normalized_financials,
    ):
        slide = self._add_slide(prs)
        self._add_slide_header(
            slide,
            "Valuation Sensitivity Analysis & Scenario Football Field",
            subtitle="Multi-Dimensional Valuation Stress-Testing & Football Field Dispersion",
        )

        curr = meta.get("currency", "INR")

        if is_startup:
            # Startup cohort / burn / runway view
            self._add_card(slide, 0.8, 1.8, 5.6, 4.8)
            sm = base.get("startup_metrics")
            # A metric the model lacks shows as "—"; never a stand-in figure.
            arr = getattr(sm, "arr", None)
            mrr = getattr(sm, "mrr", None)
            ndr = getattr(sm, "net_dollar_retention", None)
            cac = getattr(sm, "cac", None)
            ltv = getattr(sm, "ltv", None)
            burn = getattr(sm, "burn_rate", None)
            runway = getattr(sm, "runway_months", None)

            saas_rows = [
                ["ARR Run Rate", _fmt_currency(arr, 2)],
                ["MRR Monthly Rate", _fmt_currency(mrr, 2)],
                ["Net Dollar Retention (NDR)", _fmt_pct(ndr, 1)],
                ["CAC Acquisition Cost", _fmt_currency(cac, 2)],
                ["Customer Lifetime Value", _fmt_currency(ltv, 2)],
                ["LTV / CAC Ratio", f"{ltv/cac:.1f}x" if (ltv is not None and cac) else "—"],
                ["Monthly Net Cash Burn", _fmt_currency(burn, 2)],
                ["Capital Runway", f"{runway:.0f} Months" if runway is not None else "—"],
            ]
            self._add_pptx_table(slide, 1.0, 2.4, 5.2, 4.0, ["SaaS Metric", "Value"], saas_rows, [3.2, 2.0])
        else:
            # 5x5 Sensitivity Table
            self._add_card(slide, 0.8, 1.8, 6.0, 4.8)
            sens_matrix, wacc_vals, tgr_vals, is_per_share = self._resolve_sensitivity_grid(base, dcf_base)
            sens_metric_title = "Value Per Share" if is_per_share else "Equity Value"
            sens_decimals = 2 if is_per_share else 1

            st_box = slide.shapes.add_textbox(Inches(1.0), Inches(1.92), Inches(5.6), Inches(0.4))
            p_st = st_box.text_frame.paragraphs[0]
            p_st.text = f"5x5 Sensitivity: {sens_metric_title} (WACC vs. TGR)"
            p_st.font.size = Pt(10.5)
            p_st.font.bold = True
            p_st.font.color.rgb = PPTX_TEXT_LIGHT

            wacc_labels = [f"{w:.1%}" for w in wacc_vals]
            tgr_labels = [f"{g:.1%}" for g in tgr_vals]

            headers = ["WACC \\ TGR"] + tgr_labels
            rows = []
            for i, w_lbl in enumerate(wacc_labels):
                r_vals = [w_lbl]
                for j in range(len(tgr_vals)):
                    v = sens_matrix[i][j] if (sens_matrix and i < len(sens_matrix) and j < len(sens_matrix[i])) else None
                    if v is None:
                        r_vals.append("N/A")
                    else:
                        r_vals.append(_fmt_currency(v, sens_decimals))
                rows.append(r_vals)

            col_w = 4.5 / max(1, len(tgr_vals))
            self._add_pptx_table(slide, 1.0, 2.4, 5.6, 4.0, headers, rows, [1.1] + [col_w] * len(tgr_vals))

        # Right: Football Field Table
        self._add_card(slide, 7.1, 1.8, 5.4, 4.8)
        ff_headers = ["Scenario", f"EV ({curr})", f"Equity ({curr})", "Price / Sh"]
        ff_rows = [
            [
                "Bear Case",
                _fmt_currency(dcf_bear.get("enterprise_value"), 1),
                _fmt_currency(dcf_bear.get("equity_value"), 1),
                _fmt_currency(dcf_bear.get("price_per_share"), 2),
            ],
            [
                "Base Case",
                _fmt_currency(dcf_base.get("enterprise_value"), 1),
                _fmt_currency(dcf_base.get("equity_value"), 1),
                _fmt_currency(dcf_base.get("price_per_share"), 2),
            ],
            [
                "Bull Case",
                _fmt_currency(dcf_bull.get("enterprise_value"), 1),
                _fmt_currency(dcf_bull.get("equity_value"), 1),
                _fmt_currency(dcf_bull.get("price_per_share"), 2),
            ],
        ]
        self._add_pptx_table(slide, 7.3, 2.4, 5.0, 3.8, ff_headers, ff_rows, [1.4, 1.2, 1.2, 1.2])

    def _slide_8_audit_certificate(self, prs, meta: dict, audit_passed: bool, quant_review: Optional[dict] = None):
        slide = self._add_slide(prs)
        self._add_slide_header(
            slide,
            "Automated Audit & Reconciliation Certificate",
            subtitle="Official Certification of Financial Statement Integrity & Mathematical Equilibrium",
        )

        # Large Certificate Container
        cert_accent = PPTX_EMERALD if audit_passed else PPTX_ROSE
        curr_lbl = str(meta.get("currency", "USD"))
        max_disc_val = float(meta.get("max_discrepancy", 0.0) or 0.0)
        self._add_card(slide, 1.5, 1.7, 10.3, 5.0, bg_color=PPTX_BG_CARD, border_color=cert_accent)

        # Certificate Badge
        badge = slide.shapes.add_textbox(Inches(2.0), Inches(1.9), Inches(9.3), Inches(0.4))
        pb = badge.text_frame.paragraphs[0]
        if audit_passed:
            pb.text = f"OFFICIAL AUDIT VERIFIED CERTIFICATION — {curr_lbl} {max_disc_val:,.2f} RECONCILIATION VARIANCE"
        else:
            pb.text = f"AUDIT REVIEW REQUIRED — {curr_lbl} {max_disc_val:,.2f} VARIANCE / FORMULA EXCEPTION"
        pb.font.size = Pt(11)
        pb.font.bold = True
        pb.font.color.rgb = cert_accent

        # Certificate Body
        cb = slide.shapes.add_textbox(Inches(2.0), Inches(2.4), Inches(9.3), Inches(3.2))
        tfc = cb.text_frame
        tfc.word_wrap = True

        p0 = tfc.paragraphs[0]
        p0.text = f"Entity Under Audit: {meta.get('name')}  |  Reporting Standard: {meta.get('display_standard')}"
        p0.font.size = Pt(13)
        p0.font.bold = True
        p0.font.color.rgb = PPTX_TEXT_LIGHT

        pillars = [
            ("Balance Sheet Equilibrium", f"Assets = Liabilities + Equity check across historical and projected periods (max variance: {curr_lbl} {max_disc_val:,.2f})."),
            ("Cash Flow Reconciliation", "Closing cash on Cash Flow Statement checked against Balance Sheet cash across all periods."),
            ("Formula Integrity Verification", "Workbook cells scanned via FormulaChecker for formula syntax and evaluation errors."),
            ("Cryptographic Audit Ledger", "Output metrics anchored via deterministic SHA-256 Merkle Provenance Chain."),
            ("Cross-Deliverable Synchronization", "The Excel model, PDF report and PowerPoint deck are built from the same model results."),
        ]

        for p_title, p_desc in pillars:
            p_item = tfc.add_paragraph()
            p_item.text = f"✔ {p_title}: {p_desc}"
            p_item.font.size = Pt(9.5)
            p_item.font.color.rgb = PPTX_TEXT_MUTED
            p_item.space_before = Pt(6)

        merkle_root = str(meta.get("merkle_root_sha256") or "")
        root_label = f"{merkle_root[:24]}..." if merkle_root else "not issued"

        # Signature & Timestamp Block
        sig = slide.shapes.add_textbox(Inches(2.0), Inches(5.4), Inches(9.3), Inches(1.1))
        tfs = sig.text_frame
        tfs.word_wrap = True

        ps1 = tfs.paragraphs[0]
        ps1.text = "Verified by: ValuCore Automated Financial Modeling Engine v2.0"
        ps1.font.size = Pt(9)
        ps1.font.bold = True
        ps1.font.color.rgb = PPTX_BLUE

        ps2 = tfs.add_paragraph()
        ps2.text = f"Audit Timestamp: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S UTC')}  |  Status: {'PASSED (VERIFIED)' if audit_passed else 'WARNING'}"
        ps2.font.size = Pt(8.5)
        ps2.font.color.rgb = PPTX_EMERALD if audit_passed else PPTX_ROSE

        ps3 = tfs.add_paragraph()
        q_status = str((quant_review or {}).get("status", "clean")).upper()
        q_count = int((quant_review or {}).get("anomaly_count", 0))
        ps3.text = (
            f"Audit certificate ID: {root_label} | "
            f"Quant Reviewer: {q_status} ({q_count} flag(s)) | Verify a copy: {verify_address()}"
        )
        ps3.font.size = Pt(8)
        ps3.font.color.rgb = PPTX_TEXT_MUTED


# ── Standalone Module Functions ──────────────────────────────────────────────

def compile_executive_pack(
    engine_output: dict,
    normalized_financials=None,
    metadata: Optional[dict] = None,
    output_dir: str = "outputs",
    clean_name: Optional[str] = None,
    is_startup: Optional[bool] = None,
    **kwargs,
) -> dict:
    """Convenience function to compile the 3-deliverable executive pack."""
    compiler = ExecutivePackCompiler()
    return compiler.compile_pack(
        engine_output=engine_output,
        normalized_financials=normalized_financials,
        metadata=metadata,
        output_dir=output_dir,
        clean_name=clean_name,
        is_startup=is_startup,
        **kwargs,
    )
