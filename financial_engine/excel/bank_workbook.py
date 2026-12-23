"""
financial_engine/excel/bank_workbook.py — Live-formula workbook for a bank valuation.

Reported accounts and rates are typed in once (blue); every other figure is an Excel formula, so
changing an input recalculates the value. Recalculated, it gives the same value as the engine.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter as col
from openpyxl.worksheet.worksheet import Worksheet

from financial_engine.reporting.bank_report import FADE, LIMITS, METHOD, RATES_TITLE
from financial_engine.valuation.bank_model import (
    FORECAST_YEARS,
    GAP_KEPT_BASE,
    GAP_KEPT_HIGH,
    GAP_KEPT_LOW,
    MAX_STARTING_GROWTH,
    ROE_YEARS,
)
from financial_engine.valuation.terminal import too_close_in_excel

AMOUNT, PERCENT, PER_SHARE, MULTIPLE = '#,##0.00;(#,##0.00);0.00', '0.00%', '#,##0.00', '0.00"x"'
_HEAD = PatternFill("solid", fgColor="15130F")
_INPUT = Font(color="0000FF")
_RULE = Border(top=Side(style="thin", color="15130F"))
FIRST = 2  # first year column (B)
LAST = FIRST + FORECAST_YEARS - 1


def _put(ws: Worksheet, ref: str, value: Any, fmt: Optional[str] = None, *, typed: bool = False,
         bold: bool = False) -> None:
    cell = ws[ref]
    cell.value = value
    if fmt:
        cell.number_format = fmt
    if typed:
        cell.font = _INPUT
    if bold:
        cell.font, cell.border = Font(bold=True), _RULE


def _header(ws: Worksheet, row: int, labels: Sequence[str]) -> None:
    for i, label in enumerate(labels, start=1):
        cell = ws.cell(row=row, column=i, value=label)
        cell.font, cell.fill = Font(bold=True, color="FFFFFF"), _HEAD
        cell.alignment = Alignment(horizontal="left" if i == 1 else "right", wrap_text=True)


def _sheet(book: Workbook, title: str, heading: str, widths: Sequence[int]) -> Worksheet:
    ws = book.create_sheet(title)
    ws.sheet_view.showGridLines = False
    ws["A1"].value, ws["A1"].font = heading, Font(bold=True, size=14)
    for i, width in enumerate(widths, start=1):
        ws.column_dimensions[col(i)].width = width
    return ws


def _inputs_sheet(book: Workbook, model: Any) -> None:
    vi, unit = model.config.valuation_inputs, model.config.metadata
    ws = _sheet(book, "Inputs", "Inputs", (46, 18, 60))
    _header(ws, 3, ["Input", "Value", "Note"])
    source = "See below for where it comes from" if unit.notes else "No source given"
    rows = (
        ("Risk-free rate", vi.risk_free_rate, PERCENT, source),
        ("Beta", vi.beta, "0.00", "See the source line on the Summary sheet"),
        ("Equity risk premium", vi.equity_risk_premium, PERCENT, source),
        ("Cost of equity", "=B4+B5*B6", PERCENT, "Risk-free rate + beta x equity risk premium"),
        ("Long-run growth", vi.terminal_growth_rate, PERCENT, f"After year 5. {source}"),
        ("Gap to cost of equity that lasts: main value", GAP_KEPT_BASE, "0%", "Judgement: half"),
        ("Gap that lasts: other end 1", GAP_KEPT_LOW, "0%", "None lasts"),
        ("Gap that lasts: other end 2", GAP_KEPT_HIGH, "0%", "All of it lasts"),
        ("Highest starting growth allowed", MAX_STARTING_GROWTH, PERCENT, "Limit on growth in equity"),
        (f"Shares outstanding ({unit.shares_unit})", vi.shares_outstanding, "#,##0.0000", "Current quote"),
        (f"Market price ({unit.currency.value})", vi.current_market_price, PER_SHARE, "Current quote"),
    )
    for r, (label, value, fmt, note) in enumerate(rows, start=4):
        _put(ws, f"A{r}", label)
        _put(ws, f"B{r}", value, fmt, typed=not str(value).startswith("="))
        _put(ws, f"C{r}", note)
    if unit.notes:
        top = len(rows) + 5
        _put(ws, f"A{top}", RATES_TITLE, bold=True)
        for r, note in enumerate(unit.notes, start=top + 1):
            _put(ws, f"A{r}", note)


def _accounts_sheet(book: Workbook, model: Any) -> Dict[str, str]:
    """Reported accounts; returns the cells holding average ROE and starting growth."""
    hist, meta = model.config.historicals, model.config.metadata
    years, n = list(meta.historical_years), len(meta.historical_years)
    ws = _sheet(book, "Accounts", f"Reported accounts ({meta.currency_unit})", (46, *[15] * n))
    _header(ws, 3, [meta.currency_unit, *years])
    labels = ("Operating income", "Costs, credit losses and other items", "Profit before tax", "Tax",
              "Profit for ordinary shareholders", "Ordinary dividends paid", "Ordinary shareholders' equity",
              "Return on average equity", "Profit kept / average equity")
    for r, label in enumerate(labels, start=4):
        _put(ws, f"A{r}", label)
    equity = [s + e for s, e in zip(hist.share_capital, hist.retained_earnings)]
    for i in range(n):
        c, before = col(FIRST + i), col(FIRST + i - 1)
        for row, series in ((4, hist.revenue), (5, hist.other_expenses), (7, hist.tax), (9, hist.dividends), (10, equity)):
            _put(ws, f"{c}{row}", series[i], AMOUNT, typed=True)
        _put(ws, f"{c}6", f"={c}4-{c}5", AMOUNT)
        _put(ws, f"{c}8", f"={c}6-{c}7", AMOUNT, bold=True)
        if i:
            _put(ws, f"{c}11", f"={c}8/AVERAGE({before}10,{c}10)", PERCENT)
            _put(ws, f"{c}12", f"=({c}8-{c}9)/AVERAGE({before}10,{c}10)", PERCENT)
    start = max(1, n - ROE_YEARS)
    a, z, base = col(FIRST + start), col(FIRST + n - 1), col(FIRST + start - 1)
    _put(ws, "A14", f"Average return on equity, last {n - start} years")
    _put(ws, "B14", f"=AVERAGE({a}11:{z}11)", PERCENT)
    _put(ws, "A15", "Yearly growth in reported equity")
    _put(ws, "B15", f"=({z}10/{base}10)^(1/{n - start})-1", PERCENT)
    _put(ws, "A16", "Average share of equity added from kept profit")
    _put(ws, "B16", f"=AVERAGE({a}12:{z}12)", PERCENT)
    _put(ws, "A17", "Starting growth in equity (the lower, within limits)")
    _put(ws, "B17", "=MAX(0,MIN(B15,B16,Inputs!B12))", PERCENT)
    if not any(hist.dividends):
        _put(ws, "A19", "Dividends were not reported by the source and are shown as zero.")
    return {"roe": "Accounts!$B$14", "growth": "Accounts!$B$17", "equity": f"Accounts!${z}$10"}


def _forecast_block(ws: Worksheet, top: int, title: str, years: Sequence[str], gap: str,
                    source: Mapping[str, str], unit: str) -> Dict[str, int]:
    """One full forecast and value; returns the rows other sheets refer to."""
    ke, g = "Inputs!$B$7", "Inputs!$B$8"
    _header(ws, top, [f"{title} ({unit})", *years])
    names = ("roe", "growth", "opening", "profit", "kept", "paid", "closing", "factor", "pv")
    labels = ("Return on opening equity", "Growth in equity", "Opening equity", "Profit for ordinary shareholders",
              "Profit kept to grow equity", "Available to shareholders", "Closing equity", "Discount factor", "Value today")
    row = {name: top + i for i, name in enumerate(names, start=1)}
    for name, label in zip(names, labels):
        _put(ws, f"A{row[name]}", label)
    for i in range(FORECAST_YEARS):
        c, before = col(FIRST + i), col(FIRST + i - 1)
        step = f"{i}/{FORECAST_YEARS - 1}"
        long_run = f"({ke}+{gap}*({source['roe']}-{ke}))"
        opening = source["equity"] if i == 0 else f"{before}{row['closing']}"
        formulas = {
            "roe": (f"={source['roe']}+({long_run}-{source['roe']})*{step}", PERCENT),
            "growth": (f"=MIN({c}{row['roe']},{source['growth']}+({g}-{source['growth']})*{step})", PERCENT),
            "opening": (f"={opening}", AMOUNT),
            "profit": (f"={c}{row['opening']}*{c}{row['roe']}", AMOUNT),
            "kept": (f"={c}{row['opening']}*{c}{row['growth']}", AMOUNT),
            "paid": (f"={c}{row['profit']}-{c}{row['kept']}", AMOUNT),
            "closing": (f"={c}{row['opening']}+{c}{row['profit']}-{c}{row['paid']}", AMOUNT),
            "factor": (f"=1/(1+{ke})^{i + 1}", "0.0000"),
            "pv": (f"={c}{row['paid']}*{c}{row['factor']}", AMOUNT),
        }
        for name, (formula, fmt) in formulas.items():
            _put(ws, f"{c}{row[name]}", formula, fmt)
    first, last, r = col(FIRST), col(LAST), row["pv"] + 2
    results = (
        ("sum", "Value today of payouts, years 1 to 5", f"=SUM({first}{row['pv']}:{last}{row['pv']})", AMOUNT),
        ("later", "Value today of payouts after that",
         f"={last}{row['paid']}*(1+{g})/({ke}-{g})*{last}{row['factor']}", AMOUNT),
        ("equity", "Equity value", f"=B{r}+B{r + 1}", AMOUNT),
        ("share", "Value per share", f"=B{r + 2}/Inputs!$B$13", PER_SHARE),
    )
    for i, (name, label, formula, fmt) in enumerate(results):
        row[name] = r + i
        _put(ws, f"A{r + i}", label)
        _put(ws, f"B{r + i}", formula, fmt, bold=name in ("equity", "share"))
    return row


def _cross_check(ws: Worksheet, row: Mapping[str, int]) -> Dict[str, int]:
    """The same value the other way: book equity plus discounted profit above the cost of equity."""
    top, ke, g = row["share"] + 2, "Inputs!$B$7", "Inputs!$B$8"
    first, last = col(FIRST), col(LAST)
    _put(ws, f"A{top}", "Profit above the cost of equity")
    _put(ws, f"A{top + 1}", "Opening equity plus profit kept")
    _put(ws, f"A{top + 2}", "Equity check: difference from closing equity")
    for i in range(FORECAST_YEARS):
        c = col(FIRST + i)
        _put(ws, f"{c}{top}", f"={c}{row['profit']}-{ke}*{c}{row['opening']}", AMOUNT)
        _put(ws, f"{c}{top + 1}", f"={c}{row['opening']}+{c}{row['kept']}", AMOUNT)
        _put(ws, f"{c}{top + 2}", f"=ROUND({c}{top + 1}-{c}{row['closing']},6)", AMOUNT)
    _put(ws, f"A{top + 4}", "Equity value by residual income")
    _put(ws, f"B{top + 4}",
         f"={first}{row['opening']}+SUMPRODUCT({first}{top}:{last}{top},{first}{row['factor']}:{last}{row['factor']})"
         f"+{last}{row['closing']}*({last}{row['roe']}-{ke})/({ke}-{g})*{last}{row['factor']}", AMOUNT)
    _put(ws, f"A{top + 5}", "Difference between the two methods")
    _put(ws, f"B{top + 5}", f"=ROUND(B{top + 4}-B{row['equity']},6)", AMOUNT)
    return {"equity": top + 2, "difference": top + 5}


def _sensitivity_sheet(book: Workbook, model: Any, row: Mapping[str, int]) -> None:
    dcf, grid = model.dcf_result, model.sensitivity
    ws = _sheet(book, "Sensitivity", "Value per share: cost of equity (down) and long-run growth (across)", (18, *[14] * 5))
    _header(ws, 3, ["", *[""] * 5])
    first, last = col(FIRST), col(LAST)
    paid = f"Valuation!${first}${row['paid']}:${last}${row['paid']}"
    profit, equity = (f"Valuation!${last}${row[name]}" for name in ("profit", "closing"))
    for j, growth in enumerate(grid.col_values):
        _put(ws, f"{col(FIRST + j)}3", f"=Inputs!$B$8+({growth - dcf.terminal_growth_rate:.6f})", PERCENT)
    for i, rate in enumerate(grid.row_values, start=4):
        _put(ws, f"A{i}", f"=Inputs!$B$7+({rate - dcf.wacc:.6f})", PERCENT)
        for j in range(len(grid.col_values)):
            c = col(FIRST + j)
            _put(ws, f"{c}{i}",
                 f'=IF({too_close_in_excel(f"$A{i}", f"{c}$3", "Inputs!$B$7", "Inputs!$B$8")},"n/a",'
                 # Faster growth is paid for with profit the bank keeps, as everywhere else in the model.
                 f"(NPV($A{i},{paid})+({profit}*(1+{c}$3)-{equity}*{c}$3)/($A{i}-{c}$3)"
                 f"/(1+$A{i})^{FORECAST_YEARS})/Inputs!$B$13)", PER_SHARE)
    _put(ws, "A10", LIMITS[1])


def _summary_sheet(ws: Worksheet, model: Any, base: Mapping[str, int], ends: List[Mapping[str, int]],
                   checks: Mapping[str, int], certificate_id: str) -> None:
    meta = model.config.metadata
    ws.title = "Summary"
    ws.sheet_view.showGridLines = False
    ws.column_dimensions["A"].width, ws.column_dimensions["B"].width = 46, 24
    ws["A1"].value, ws["A1"].font = f"{meta.name} ({meta.ticker})", Font(bold=True, size=14)
    share, both = f"Valuation!B{base['share']}", ",".join(f"Range!B{end['share']}" for end in ends)
    first, last = col(FIRST), col(LAST)
    gaps = f"Valuation!{first}{checks['equity']}:{last}{checks['equity']}"
    _header(ws, 3, ["Measure", "Result"])
    rows = (
        (f"Value per share ({meta.currency.value})", f"={share}", PER_SHARE),
        ("Range: low", f"=MIN({both})", PER_SHARE),
        ("Range: high", f"=MAX({both})", PER_SHARE),
        ("Market price", "=Inputs!B14", PER_SHARE),
        ("Value versus market", "=B4/B7-1", "+0.0%;-0.0%;0.0%"),
        (f"Equity value ({meta.currency_unit})", f"=Valuation!B{base['equity']}", AMOUNT),
        ("Price to book at this value", f"=B9/Valuation!{first}{base['opening']}", MULTIPLE),
        ("Cost of equity", "=Inputs!B7", PERCENT),
        ("Average return on equity", "=Accounts!B14", PERCENT),
        ("Equity check, largest difference in any year", f"=MAX(MAX({gaps}),-MIN({gaps}))", AMOUNT),
        ("Difference between the two methods", f"=Valuation!B{checks['difference']}", AMOUNT),
    )
    for r, (label, formula, fmt) in enumerate(rows, start=4):
        _put(ws, f"A{r}", label)
        _put(ws, f"B{r}", formula, fmt, bold=r == 4)
    notes = [meta.description, METHOD, FADE, *LIMITS, "Blue figures are inputs. Everything else is a formula."]
    if certificate_id:
        notes.append(f"Certificate ID: {certificate_id}")
    for r, note in enumerate(notes, start=17):
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=6)
        ws.cell(row=r, column=1, value=note).alignment = Alignment(wrap_text=True, vertical="top")
        ws.row_dimensions[r].height = 15 * (1 + len(note) // 95)


def build_bank_workbook(model: Any, path: str, certificate_id: str = "") -> str:
    """Write the workbook for a solved bank model and return its path."""
    meta = model.config.metadata
    book = Workbook()
    summary, years, unit = book.active, list(meta.projection_years), meta.currency_unit
    _inputs_sheet(book, model)
    source = _accounts_sheet(book, model)
    widths = (46, *[15] * FORECAST_YEARS)
    valuation = _sheet(book, "Valuation", "Forecast and value", widths)
    base = _forecast_block(valuation, 3, "Main value", years, "Inputs!$B$9", source, unit)
    checks = _cross_check(valuation, base)
    ranges = _sheet(book, "Range", "The two ends of the range", widths)
    none = _forecast_block(ranges, 3, "None of the gap lasts", years, "Inputs!$B$10", source, unit)
    whole = _forecast_block(ranges, none["share"] + 3, "All of the gap lasts", years, "Inputs!$B$11", source, unit)
    _sensitivity_sheet(book, model, base)
    _summary_sheet(summary, model, base, [none, whole], checks, certificate_id)
    book.calculation.fullCalcOnLoad = True
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    book.save(path)
    return path
