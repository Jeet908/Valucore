"""
financial_engine/reporting/bank_report.py — What a bank report says, written once.

The HTML, memo, PDF and PowerPoint for a bank all print these rows, taken from the solved model,
so no two files can show different figures. Lines that mean nothing for a bank (cost of goods,
EBITDA, working capital, operating debt, buyout returns) are left out.
"""
from __future__ import annotations

import html as html_lib
from dataclasses import dataclass
from typing import Any, Dict, List, Sequence

from financial_engine.core.accounting import difference_text
from financial_engine.reporting.quant_agents import QuantAnomaly, QuantReviewReport
from financial_engine.valuation.bank_model import (
    FORECAST_YEARS,
    BankForecast,
    BankValueRange,
    bank_forecast_of,
    bank_value_range,
)

LOW_COST_OF_EQUITY = 0.065
WIDE_RANGE = 0.60
LARGE_MARKET_GAP = 0.50
HIGH_TERMINAL_SHARE = 0.75

RATES_TITLE = "Where the rates come from"
METHOD = (
    "Residual income method. A bank's deposits and borrowings are its raw material, so it is valued on "
    "shareholders' equity rather than on enterprise value. Each year's profit is return on equity times "
    "opening equity; profit not needed to grow equity is treated as available to shareholders and "
    "discounted at the cost of equity."
)
FADE = (
    "Return on equity starts at the three-year average and moves in a straight line until half of its gap "
    "to the cost of equity remains, which is then held. The range shows the value if none of the gap "
    "lasts, and if all of it lasts."
)
LIMITS = (
    "Regulatory capital needs, credit losses and one-off items are not forecast separately; they enter "
    "only through reported profit and equity.",
    "The sensitivity table and the simulation change the discount rate and long-run growth while keeping "
    "the forecast payouts as they are.",
)

Row = List[str]


@dataclass(frozen=True)
class BankReport:
    name: str
    ticker: str
    industry: str
    currency: str
    unit: str
    source: str
    price: float
    value: float
    values: BankValueRange
    forecast: BankForecast
    headline: List[Row]
    history_header: Row
    history: List[Row]
    forecast_header: Row
    forecast_rows: List[Row]
    bridge: List[Row]
    range_rows: List[Row]
    sensitivity_header: Row
    sensitivity: List[Row]
    simulation: List[Row]
    rate_notes: List[str]  # where the rates came from; empty when the settings do not say
    review: Dict[str, Any]

    @property
    def gap(self) -> float:
        return self.value / self.price - 1.0


def _amount(value: float, places: int = 1) -> str:
    text = f"{abs(value):,.{places}f}"
    return f"({text})" if value < 0 and float(text.replace(",", "")) else text


def _percent(value: float) -> str:
    return f"{value * 100.0:.1f}%"


def review_bank(model: Any) -> Dict[str, Any]:
    """Points a reader should weigh before relying on a bank value."""
    dcf, values = model.dcf_result, bank_value_range(model)
    price = float(model.config.valuation_inputs.current_market_price or 0.0)
    found: List[QuantAnomaly] = []
    if dcf.wacc < LOW_COST_OF_EQUITY:
        found.append(QuantAnomaly(
            "BANK_LOW_COST_OF_EQUITY", "HIGH", "Low cost of equity",
            f"Cost of equity {dcf.wacc:.2%} (beta {model.config.valuation_inputs.beta:.2f})",
            "A small change in this rate moves the value a lot. Test a higher beta before relying on the result.",
        ))
    if (values.high - values.low) / values.base > WIDE_RANGE:
        found.append(QuantAnomaly(
            "BANK_WIDE_RANGE", "MEDIUM", "Wide range of value",
            f"{values.low:,.2f} to {values.high:,.2f} per share",
            "The answer depends on how long above- or below-normal profits last. Quote the range, not one figure.",
        ))
    if price > 0 and abs(values.base / price - 1.0) > LARGE_MARKET_GAP:
        found.append(QuantAnomaly(
            "BANK_MARKET_GAP", "HIGH", "Value is far from the market price",
            f"{values.base / price - 1.0:+.0%} versus market",
            "Check the beta, recent one-off profits and mergers, and explain the gap before using the value.",
        ))
    terminal_share = dcf.pv_terminal_value_gordon / dcf.enterprise_value
    if terminal_share > HIGH_TERMINAL_SHARE:
        found.append(QuantAnomaly(
            "BANK_TERMINAL_SHARE", "MEDIUM", "Most of the value lies beyond year five",
            f"{terminal_share:.0%} of value", "Check long-run growth and long-run return on equity.",
        ))
    if not any(model.config.historicals.dividends):
        found.append(QuantAnomaly(
            "BANK_DIVIDENDS_MISSING", "MEDIUM", "No dividends in the accounts used",
            "Dividends not reported by the source", "Confirm dividends from the annual report.",
        ))
    high = any(item.severity == "HIGH" for item in found)
    status = "critical" if high and len(found) > 1 else ("attention" if found else "clean")
    summary = (
        f"{len(found)} point(s) to weigh: " + "; ".join(item.title for item in found) + "."
        if found else "None of the bank checks raised a point."
    )
    return QuantReviewReport(status, tuple(found), summary).to_dict()


def build_bank_report(model: Any) -> BankReport:
    cfg, dcf, mc, grid = model.config, model.dcf_result, model.monte_carlo, model.sensitivity
    meta, hist = cfg.metadata, cfg.historicals
    income, balance = model.income_statement, model.balance_sheet
    years, projected = list(meta.historical_years), list(meta.projection_years)
    n = len(years)
    values, forecast = bank_value_range(model), bank_forecast_of(model)
    currency, price = meta.currency.value, float(cfg.valuation_inputs.current_market_price)
    equity = list(balance.net_fixed_assets[:n])

    def money(value: float) -> str:
        return f"{currency} {value:,.2f}"

    returns = ["n/a"] + [_percent(income.pat[i] / ((equity[i] + equity[i - 1]) / 2.0)) for i in range(1, n)]
    history = [
        ["Operating income", *map(_amount, hist.revenue)],
        ["Costs, credit losses and other items", *(_amount(-v) for v in hist.other_expenses)],
        ["Profit before tax", *map(_amount, income.pbt[:n])],
        ["Tax", *(_amount(-v) for v in hist.tax)],
        ["Profit for ordinary shareholders", *map(_amount, income.pat[:n])],
        ["Ordinary dividends paid", *map(_amount, hist.dividends)] if any(hist.dividends)
        else ["Ordinary dividends paid", *["not reported"] * n],
        ["Ordinary shareholders' equity", *map(_amount, equity)],
        ["Return on average equity", *returns],
    ]
    kept = [profit - paid for profit, paid in zip(forecast.profit, dcf.fcff)]
    forecast_rows = [
        ["Return on opening equity", *map(_percent, forecast.roe)],
        ["Growth in equity", *map(_percent, forecast.growth)],
        ["Profit for ordinary shareholders", *map(_amount, forecast.profit)],
        ["Profit kept to grow equity", *(_amount(-v) for v in kept)],
        ["Available to shareholders", *map(_amount, dcf.fcff)],
        ["Value today", *map(_amount, dcf.pv_fcff)],
        ["Closing shareholders' equity", *map(_amount, balance.net_fixed_assets[n:])],
    ]
    rows = [
        [f"{rate:.1%}", *("n/a" if cell is None else f"{cell:,.2f}" for cell in line)]
        for rate, line in zip(grid.row_values, grid.matrix)
    ]
    return BankReport(
        name=meta.name, ticker=meta.ticker, industry=meta.industry, currency=currency, unit=meta.currency_unit,
        source=meta.description, price=price, value=dcf.value_per_share, values=values, forecast=forecast,
        headline=[
            ["Value per share", money(dcf.value_per_share)],
            ["Range per share", f"{currency} {values.low:,.2f} to {values.high:,.2f}"],
            ["Market price", money(price)],
            ["Value versus market", f"{dcf.value_per_share / price - 1.0:+.1%}"],
            ["Equity value", f"{dcf.equity_value:,.1f} ({meta.currency_unit})"],
            ["Price to book at this value", f"{values.price_to_book:.2f}x"],
            ["Cost of equity", f"{dcf.wacc:.2%}"],
            ["Three-year average return on equity", _percent(values.average_roe)],
        ],
        history_header=[meta.currency_unit, *years],
        history=history,
        forecast_header=[meta.currency_unit, *projected],
        forecast_rows=forecast_rows,
        bridge=[
            [f"Value today of payouts, years 1 to {FORECAST_YEARS}", _amount(dcf.sum_pv_fcff)],
            ["Value today of payouts after that", _amount(dcf.pv_terminal_value_gordon)],
            ["Equity value", _amount(dcf.equity_value)],
            [f"Shares ({meta.shares_unit})", f"{dcf.shares_outstanding:,.3f}"],
            ["Value per share", money(dcf.value_per_share)],
        ],
        range_rows=[
            ["Low: returns settle at the lower end", money(values.low)],
            ["Main value: half the gap to the cost of equity lasts", money(values.base)],
            ["High: returns settle at the higher end", money(values.high)],
        ],
        sensitivity_header=["Cost of equity / growth", *(f"{g:.1%}" for g in grid.col_values)],
        sensitivity=rows,
        simulation=[
            ["Simulated outcomes", f"{mc.iterations:,}"],
            ["10th percentile", money(mc.pct_10)],
            ["Median", money(mc.median_price)],
            ["90th percentile", money(mc.pct_90)],
            ["Outcomes above the market price", f"{mc.prob_undervalued:.1f}%"],
        ],
        rate_notes=list(meta.notes),
        review=review_bank(model),
    )


def _markdown_table(header: Sequence[str], rows: Sequence[Row]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join([":---"] + ["---:"] * (len(header) - 1)) + "|"]
    return "\n".join(lines + ["| " + " | ".join(row) + " |" for row in rows])


def _review_lines(report: BankReport) -> List[str]:
    return [f"{a['title']} ({a['metric']}). {a['recommendation']}" for a in report.review["anomalies"]]


def render_bank_memo(model: Any) -> str:
    r = build_bank_report(model)
    points = "\n".join(f"- {line}" for line in _review_lines(r)) or f"- {r.review['summary']}"
    limits = "\n".join(f"- {line}" for line in LIMITS)
    rates = "".join(f"- {line}\n" for line in r.rate_notes)
    rates = f"## {RATES_TITLE}\n\n{rates}\n" if rates else ""
    return f"""# Valuation memo: {r.name} ({r.ticker})

{r.source}

## Result

{_markdown_table(["Measure", "Result"], r.headline)}

## Method

{METHOD}

{FADE}

{rates}## Range of value

{_markdown_table(["Case", "Per share"], r.range_rows)}

## Reported accounts

{_markdown_table(r.history_header, r.history)}

## Forecast

{_markdown_table(r.forecast_header, r.forecast_rows)}

## From payouts to value per share

{_markdown_table(["Step", r.unit], r.bridge)}

## Sensitivity: value per share ({r.currency})

{_markdown_table(r.sensitivity_header, r.sensitivity)}

## Simulation

{_markdown_table(["Measure", "Result"], r.simulation)}

## Points to weigh

{points}

## Limits of this valuation

{limits}

## Model checks

{_checks_text(model)}
"""


def _checks_text(model: Any) -> str:
    """What the software checked on this bank, and how it came out."""
    check, = model.audit_certificate.checks
    return (f"{check.name}: {'passed' if check.passed else 'failed'} (largest difference {difference_text(check.max_discrepancy)}). "
            "This is an automatic check by the software, not an audit, and it does not cover the bank's own balance sheet. "
            "This is a working aid, not investment advice.")


_CSS = """
:root{--ink:#15130f;--paper:#f4f1ea;--rule:#d9d3c4;--muted:#6b6558;--accent:#b8321d}
*{box-sizing:border-box}html,body{overflow-x:clip}
body{margin:0;background:var(--paper);color:var(--ink);font:16px/1.5 Georgia,serif}
main{max-width:1080px;margin:0 auto;padding:32px 20px 64px}
h1{font-size:2rem;margin:0}h2{font-size:1.25rem;margin:40px 0 8px}
p{max-width:75ch}.note{color:var(--muted)}
.value{font-size:3rem;line-height:1.1;margin:24px 0 4px}.range{font-size:1.25rem;margin:0}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
th,td{padding:8px 10px;border-bottom:1px solid var(--rule);text-align:right;white-space:nowrap}
th:first-child,td:first-child{text-align:left;white-space:normal}th{color:var(--muted);font-weight:400}
"""


def _html_table(header: Sequence[str], rows: Sequence[Row]) -> str:
    def cells(tag: str, items: Sequence[str]) -> str:
        return "".join(f"<{tag}>{html_lib.escape(item)}</{tag}>" for item in items)

    body = "".join(f"<tr>{cells('td', row)}</tr>" for row in rows)
    return f'<div class="scroll"><table><thead><tr>{cells("th", header)}</tr></thead><tbody>{body}</tbody></table></div>'


def render_bank_html(model: Any) -> str:
    r = build_bank_report(model)
    esc = html_lib.escape
    points = "".join(f"<li>{esc(line)}</li>" for line in _review_lines(r)) or f"<li>{esc(r.review['summary'])}</li>"
    sections = (
        ("Result", _html_table(["Measure", "Result"], r.headline)),
        ("Range of value", f"<p>{esc(FADE)}</p>" + _html_table(["Case", "Per share"], r.range_rows)),
        ("Reported accounts", _html_table(r.history_header, r.history)),
        ("Forecast", f"<p>{esc(METHOD)}</p>" + _html_table(r.forecast_header, r.forecast_rows)),
        *([(RATES_TITLE, "<ul>" + "".join(f"<li>{esc(x)}</li>" for x in r.rate_notes) + "</ul>")] if r.rate_notes else []),
        ("From payouts to value per share", _html_table(["Step", r.unit], r.bridge)),
        (f"Sensitivity: value per share ({r.currency})", _html_table(r.sensitivity_header, r.sensitivity)),
        ("Simulation", _html_table(["Measure", "Result"], r.simulation)),
        ("Points to weigh", f"<ul>{points}</ul>"),
        ("Limits of this valuation", "<ul>" + "".join(f"<li>{esc(x)}</li>" for x in LIMITS) + "</ul>"),
        ("Model checks", f"<p>{esc(_checks_text(model))}</p>"),
    )
    body = "".join(f"<section><h2>{esc(title)}</h2>{content}</section>" for title, content in sections)
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{esc(r.name)} valuation</title><style>{_CSS}</style></head>
<body><main><h1>{esc(r.name)} ({esc(r.ticker)})</h1><p class="note">{esc(r.source)}</p>
<p class="value">{esc(r.currency)} {r.value:,.2f}</p>
<p class="range">per share, in a range of {r.values.low:,.2f} to {r.values.high:,.2f}. Market price {r.price:,.2f}.</p>
{body}</main></body></html>"""
