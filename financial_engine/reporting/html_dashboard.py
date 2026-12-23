"""
Interactive Standalone HTML5/CSS3/JavaScript Financial Dashboard Generator.
Renders interactive financial statements, waterfall charts, 2D sensitivity heatmaps, and Monte Carlo distributions.
"""

import html as html_lib
import json
from typing import Any, Dict, Optional
from financial_engine.core.accounting import difference_text
from financial_engine.engine import FinancialModel


def _heat_cell(value: Optional[float]) -> str:
    if value is None:
        return "<td>n/a</td>"
    red, green = (280 - value) * 2 if value < 280 else 30, value * 0.9 if value < 300 else 200
    return f'<td style="background: rgba({red}, {green}, 100, 0.25);">{value:.0f}</td>'


class HTMLDashboardGenerator:
    """Generates an institutional-grade, zero-dependency, interactive HTML dashboard."""

    def __init__(self, model: FinancialModel):
        self.model = model

    def render(self) -> str:
        m = self.model
        cfg = m.config
        meta = cfg.metadata
        dcf = m.dcf_result
        mc = m.monte_carlo
        audit = m.audit_certificate
        checks_text = "Accounting checks passed" if audit.is_valid else "Accounting checks need review"
        checks_colour = "var(--accent-green)" if audit.is_valid else "var(--accent-red)"
        balance_difference = max((abs(assets - claims) for assets, claims in zip(
            m.balance_sheet.total_assets, m.balance_sheet.total_liabilities_and_equity)), default=0.0)
        sens = m.sensitivity
        scenarios = m.scenarios
        comps = m.comps_result
        lbo = m.lbo_result

        # Calculate upside
        curr_price = cfg.valuation_inputs.current_market_price or dcf.value_per_share
        upside_pct = ((dcf.value_per_share / curr_price) - 1.0) * 100.0 if curr_price > 0 else 0.0
        upside_color = "#10b981" if upside_pct >= 0 else "#ef4444"
        upside_sign = "+" if upside_pct >= 0 else ""

        rate_sources = "".join(f"<li>{html_lib.escape(note)}</li>" for note in meta.notes)
        rate_sources = (
            '<div class="table-wrapper"><h3 style="margin-bottom: 12px; font-size: 15px;">Where the rates come from</h3>'
            f'<ul style="padding-left: 18px;">{rate_sources}</ul></div>'
        ) if rate_sources else ""

        # Years
        all_years = meta.historical_years + meta.projection_years
        last_reported = meta.historical_years[-1].removesuffix("A")

        histogram_bins = mc.histogram_bins
        histogram_counts = mc.histogram_counts
        histogram_min = histogram_bins[0] if histogram_bins else mc.min_price
        histogram_max = histogram_bins[-1] if histogram_bins else mc.max_price
        histogram_range = max(histogram_max - histogram_min, 1e-12)
        max_count = max(histogram_counts, default=0) or 1
        chart_left, chart_top, chart_width, chart_height = 54, 16, 650, 170
        bin_width = chart_width / max(len(histogram_counts), 1)
        bars = "".join(
            f'<rect x="{chart_left + i * bin_width + 1:.1f}" '
            f'y="{chart_top + chart_height - count / max_count * chart_height:.1f}" '
            f'width="{max(1.0, bin_width - 2):.1f}" '
            f'height="{count / max_count * chart_height:.1f}" rx="2" '
            f'fill="#38bdf8"><title>{meta.currency.value} '
            f'{histogram_bins[i]:.2f} to {histogram_bins[i + 1]:.2f}: '
            f'{count:,} simulations</title></rect>'
            for i, count in enumerate(histogram_counts)
            if i + 1 < len(histogram_bins)
        )
        median_x = chart_left + (mc.median_price - histogram_min) / histogram_range * chart_width
        market_marker = ""
        if histogram_min <= curr_price <= histogram_max:
            market_x = chart_left + (curr_price - histogram_min) / histogram_range * chart_width
            market_marker = (
                f'<line x1="{market_x:.1f}" x2="{market_x:.1f}" y1="{chart_top}" '
                f'y2="{chart_top + chart_height}" stroke="#f87171" stroke-dasharray="4 4"/>'
            )
        mc_histogram_svg = f"""
        <svg class="svg-chart" viewBox="0 0 720 240" role="img"
             aria-label="Monte Carlo distribution of simulated share prices">
          <title>Monte Carlo Price Distribution ({mc.iterations:,} simulations)</title>
          <line x1="{chart_left}" x2="{chart_left + chart_width}" y1="{chart_top + chart_height}"
                y2="{chart_top + chart_height}" stroke="#64748b"/>
          <line x1="{chart_left}" x2="{chart_left}" y1="{chart_top}"
                y2="{chart_top + chart_height}" stroke="#64748b"/>
          <text x="4" y="{chart_top + 5}" fill="#94a3b8" font-size="11">{max(histogram_counts, default=0):,}</text>
          <text x="34" y="{chart_top + chart_height}" fill="#94a3b8" font-size="11">0</text>
          {bars}
          <line x1="{median_x:.1f}" x2="{median_x:.1f}" y1="{chart_top}"
                y2="{chart_top + chart_height}" stroke="#34d399" stroke-dasharray="4 4"/>
          {market_marker}
          <text x="{chart_left}" y="210" fill="#94a3b8" font-size="11" text-anchor="start">
            {meta.currency.value} {histogram_min:.1f}</text>
          <text x="{chart_left + chart_width}" y="210" fill="#94a3b8" font-size="11" text-anchor="end">
            {meta.currency.value} {histogram_max:.1f}</text>
          <text x="358" y="230" fill="#94a3b8" font-size="11" text-anchor="middle">
            Implied share price ({meta.currency.value})</text>
          <text x="{chart_left + chart_width - 130}" y="14" fill="#34d399" font-size="11">
            Median {meta.currency.value} {mc.median_price:.1f}</text>
          {f'<text x="{chart_left + chart_width - 130}" y="29" fill="#f87171" font-size="11">Market {meta.currency.value} {curr_price:.1f}</text>' if market_marker else ''}
        </svg>"""

        # Prepare JSON data for interactive frontend
        frontend_data = {
            "years": all_years,
            "revenue": m.income_statement.revenue,
            "ebitda": m.income_statement.ebitda,
            "ebit": m.income_statement.ebit,
            "pat": m.income_statement.pat,
            "cash": m.balance_sheet.cash,
            "total_assets": m.balance_sheet.total_assets,
            "debt": m.balance_sheet.debt,
            "total_liab_equity": m.balance_sheet.total_liabilities_equity,
            "balance_check": m.balance_sheet.balance_check,
            "fcff": dcf.fcff,
            "pv_fcff": dcf.pv_fcff,
            "sens_matrix": sens.matrix,
            "sens_rows": sens.row_values,
            "sens_cols": sens.col_values,
            "mc_bins": mc.histogram_bins,
            "mc_counts": mc.histogram_counts,
        }

        html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{meta.name} - Automated Valuation & Financial Modeling Engine</title>
<style>
:root {{
  --bg-primary: #0f172a;
  --bg-card: #1e293b;
  --bg-subtle: #334155;
  --border: #475569;
  --text-main: #f8fafc;
  --text-muted: #94a3b8;
  --accent-blue: #38bdf8;
  --accent-green: #34d399;
  --accent-yellow: #fbbf24;
  --accent-red: #f87171;
  --accent-purple: #c084fc;
}}
* {{ box-sizing: border-box; margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; }}
body {{ background-color: var(--bg-primary); color: var(--text-main); line-height: 1.5; padding: 24px; }}
.container {{ max-width: 1400px; margin: 0 auto; }}

/* Header */
.header {{ display: flex; justify-content: space-between; align-items: center; padding-bottom: 20px; border-bottom: 1px solid var(--border); margin-bottom: 24px; }}
.header h1 {{ font-size: 26px; font-weight: 700; color: #fff; }}
.header .badge {{ display: inline-block; padding: 4px 12px; border-radius: 9999px; font-size: 12px; font-weight: 600; text-transform: uppercase; }}
.badge-checks {{ color: {checks_colour}; border: 1px solid {checks_colour}; }}

/* KPI Cards */
.kpi-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 16px; margin-bottom: 28px; }}
.kpi-card {{ background: var(--bg-card); border: 1px solid var(--border); border-radius: 10px; padding: 18px; }}
.kpi-label {{ font-size: 12px; text-transform: uppercase; color: var(--text-muted); font-weight: 600; margin-bottom: 6px; }}
.kpi-value {{ font-size: 24px; font-weight: 700; color: #fff; }}
.kpi-sub {{ font-size: 12px; margin-top: 4px; }}

/* Tabs */
.tabs {{ display: flex; gap: 8px; border-bottom: 1px solid var(--border); margin-bottom: 20px; }}
.tab-btn {{ background: none; border: none; padding: 10px 18px; font-size: 14px; font-weight: 600; color: var(--text-muted); cursor: pointer; border-bottom: 2px solid transparent; transition: all 0.2s; }}
.tab-btn.active {{ color: var(--accent-blue); border-bottom-color: var(--accent-blue); }}
.tab-content {{ display: none; }}
.tab-content.active {{ display: block; }}

/* Tables */
.table-wrapper {{ overflow-x: auto; background: var(--bg-card); border: 1px solid var(--border); border-radius: 10px; padding: 16px; margin-bottom: 24px; }}
table {{ width: 100%; border-collapse: collapse; font-size: 13px; text-align: right; }}
th, td {{ padding: 8px 12px; border-bottom: 1px solid rgba(255,255,255,0.05); }}
th {{ text-align: right; color: var(--text-muted); font-weight: 600; }}
th:first-child, td:first-child {{ text-align: left; font-weight: 600; }}
tr.header-row th {{ background: var(--bg-subtle); color: #fff; }}
tr.total-row td {{ font-weight: 700; border-top: 1px solid var(--border); border-bottom: 2px solid var(--border); color: #fff; }}
tr.highlight-row td {{ background: rgba(56, 189, 248, 0.08); font-weight: 600; }}

/* Valuation Bridge Waterfall */
.bridge-grid {{ display: grid; grid-template-columns: repeat(5, 1fr); gap: 12px; background: var(--bg-card); border: 1px solid var(--border); border-radius: 10px; padding: 20px; margin-bottom: 24px; }}
.bridge-step {{ background: var(--bg-subtle); padding: 14px; border-radius: 8px; text-align: center; }}
.bridge-step .b-title {{ font-size: 11px; text-transform: uppercase; color: var(--text-muted); margin-bottom: 4px; }}
.bridge-step .b-val {{ font-size: 18px; font-weight: 700; color: #fff; }}

/* Heatmap Table */
.heatmap-table td {{ text-align: center; font-weight: 600; border-radius: 4px; padding: 10px; }}

/* Grid 2-col */
.grid-2 {{ display: grid; grid-template-columns: 1fr 1fr; gap: 20px; margin-bottom: 24px; }}
@media(max-width: 900px) {{ .grid-2 {{ grid-template-columns: 1fr; }} }}

/* Bar chart canvas */
.chart-box {{ background: var(--bg-card); border: 1px solid var(--border); border-radius: 10px; padding: 20px; }}
.chart-title {{ font-size: 15px; font-weight: 700; margin-bottom: 14px; color: #fff; }}
.svg-chart {{ width: 100%; height: 220px; }}

/* Invariant Badges */
.audit-list {{ list-style: none; }}
.audit-item {{ display: flex; justify-content: space-between; padding: 10px 14px; border-bottom: 1px solid rgba(255,255,255,0.05); font-size: 13px; }}
.audit-item:last-child {{ border-bottom: none; }}
.pass-tag, .fail-tag {{ color: var(--accent-green); font-weight: 700; }}
.fail-tag {{ color: var(--accent-red); }}

/* Footer */
.footer {{ text-align: center; margin-top: 40px; padding-top: 20px; border-top: 1px solid var(--border); font-size: 12px; color: var(--text-muted); }}
</style>
</head>
<body>

<div class="container">
  <!-- Top Navigation & Status -->
  <div class="header">
    <div>
      <h1>{meta.name} ({meta.ticker})</h1>
      <p style="color: var(--text-muted); font-size: 13px;">{meta.industry} &bull; Currency: {meta.currency_unit}</p>
    </div>
    <div>
      <span class="badge badge-checks">{checks_text}</span>
    </div>
  </div>

  <!-- Key Metrics Bar -->
  <div class="kpi-grid">
    <div class="kpi-card">
      <div class="kpi-label">Implied Share Price</div>
      <div class="kpi-value">{meta.currency.value} {dcf.value_per_share:.0f}</div>
      <div class="kpi-sub" style="color: {upside_color}; font-weight: 600;">{upside_sign}{upside_pct:.1f}% vs Market ({curr_price:.0f})</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">Enterprise Value</div>
      <div class="kpi-value">{dcf.enterprise_value:,.1f}</div>
      <div class="kpi-sub" style="color: var(--text-muted);">{meta.currency_unit}</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">Equity Value</div>
      <div class="kpi-value">{dcf.equity_value:,.1f}</div>
      <div class="kpi-sub" style="color: var(--text-muted);">{dcf.shares_outstanding:.1f} {meta.shares_unit} shares</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">WACC (Discount Rate)</div>
      <div class="kpi-value">{dcf.wacc*100:.1f}%</div>
      <div class="kpi-sub" style="color: var(--text-muted);">Ke: {dcf.wacc_details.cost_of_equity*100:.1f}% | Kd: {dcf.wacc_details.after_tax_cost_of_debt*100:.1f}%</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">Terminal Value %</div>
      <div class="kpi-value">{(dcf.pv_terminal_value_gordon / dcf.enterprise_value)*100:.1f}%</div>
      <div class="kpi-sub" style="color: var(--text-muted);">Perpetuity Growth: {dcf.terminal_growth_rate*100:.1f}%</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">Largest balance difference</div>
      <div class="kpi-value" style="color: {checks_colour};">{difference_text(balance_difference)}</div>
      <div class="kpi-sub" style="color: var(--text-muted);">Assets less liabilities and equity, any year</div>
    </div>
  </div>

  <!-- Enterprise to Equity Value Bridge -->
  <div class="bridge-grid">
    <div class="bridge-step">
      <div class="b-title">1. Enterprise Value</div>
      <div class="b-val">{dcf.enterprise_value:,.1f}</div>
    </div>
    <div class="bridge-step">
      <div class="b-title">2. Less: Debt (Base)</div>
      <div class="b-val" style="color: var(--accent-red);">- {dcf.base_debt:,.1f}</div>
    </div>
    <div class="bridge-step">
      <div class="b-title">3. Add: Cash (Base)</div>
      <div class="b-val" style="color: var(--accent-green);">+ {dcf.base_cash:,.1f}</div>
    </div>
    <div class="bridge-step">
      <div class="b-title">4. Net Equity Value</div>
      <div class="b-val" style="color: var(--accent-blue);">{dcf.equity_value:,.1f}</div>
    </div>
    <div class="bridge-step">
      <div class="b-title">5. Per Share Fair Value</div>
      <div class="b-val" style="color: var(--accent-green);">{meta.currency.value} {dcf.value_per_share:.0f}</div>
    </div>
  </div>

  <!-- Navigation Tabs -->
  <div class="tabs">
    <button class="tab-btn active" onclick="switchTab('tab-is')">Income Statement</button>
    <button class="tab-btn" onclick="switchTab('tab-bs')">Balance Sheet</button>
    <button class="tab-btn" onclick="switchTab('tab-cf')">Cash Flow</button>
    <button class="tab-btn" onclick="switchTab('tab-schedules')">Schedules</button>
    <button class="tab-btn" onclick="switchTab('tab-dcf')">DCF & Valuation</button>
    <button class="tab-btn" onclick="switchTab('tab-sim')">Sensitivity & Monte Carlo</button>
    <button class="tab-btn" onclick="switchTab('tab-audit')">Accounting Checks</button>
  </div>

  <!-- TAB 1: Income Statement -->
  <div id="tab-is" class="tab-content active">
    <div class="table-wrapper">
      <table>
        <thead>
          <tr class="header-row">
            <th>Line Item ({meta.currency_unit})</th>
            {''.join(f'<th>{yr}</th>' for yr in all_years)}
          </tr>
        </thead>
        <tbody>
          <tr>
            <td>Revenue</td>
            {''.join(f'<td>{v:,.1f}</td>' for v in m.income_statement.revenue)}
          </tr>
          <tr>
            <td>Cost of Goods Sold (COGS)</td>
            {''.join(f'<td>({v:,.1f})</td>' for v in m.income_statement.cogs)}
          </tr>
          <tr class="highlight-row">
            <td>Gross Profit</td>
            {''.join(f'<td>{v:,.1f}</td>' for v in m.income_statement.gross_profit)}
          </tr>
          <tr>
            <td>Employee Costs</td>
            {''.join(f'<td>({v:,.1f})</td>' for v in m.income_statement.employee_costs)}
          </tr>
          <tr>
            <td>Other Expenses</td>
            {''.join(f'<td>({v:,.1f})</td>' for v in m.income_statement.other_expenses)}
          </tr>
          <tr class="total-row">
            <td>EBITDA</td>
            {''.join(f'<td>{v:,.1f}</td>' for v in m.income_statement.ebitda)}
          </tr>
          <tr>
            <td>Depreciation</td>
            {''.join(f'<td>({v:,.1f})</td>' for v in m.income_statement.depreciation)}
          </tr>
          <tr class="highlight-row">
            <td>EBIT (Operating Profit)</td>
            {''.join(f'<td>{v:,.1f}</td>' for v in m.income_statement.ebit)}
          </tr>
          <tr>
            <td>Interest Expense</td>
            {''.join(f'<td>({v:,.1f})</td>' for v in m.income_statement.interest)}
          </tr>
          <tr>
            <td>Profit Before Tax (PBT)</td>
            {''.join(f'<td>{v:,.1f}</td>' for v in m.income_statement.pbt)}
          </tr>
          <tr>
            <td>Tax Expense</td>
            {''.join(f'<td>({v:,.1f})</td>' for v in m.income_statement.tax)}
          </tr>
          <tr class="total-row">
            <td>Net Profit (PAT)</td>
            {''.join(f'<td>{v:,.1f}</td>' for v in m.income_statement.pat)}
          </tr>
          <tr>
            <td>Gross Margin %</td>
            {''.join(f'<td>{v*100:.1f}%</td>' for v in m.income_statement.gross_margin)}
          </tr>
          <tr>
            <td>EBITDA Margin %</td>
            {''.join(f'<td>{v*100:.1f}%</td>' for v in m.income_statement.ebitda_margin)}
          </tr>
          <tr>
            <td>Net Profit Margin %</td>
            {''.join(f'<td>{v*100:.1f}%</td>' for v in m.income_statement.net_margin)}
          </tr>
        </tbody>
      </table>
    </div>
  </div>

  <!-- TAB 2: Balance Sheet -->
  <div id="tab-bs" class="tab-content">
    <div class="table-wrapper">
      <table>
        <thead>
          <tr class="header-row">
            <th>Balance Sheet Items ({meta.currency_unit})</th>
            {''.join(f'<th>{yr}</th>' for yr in all_years)}
          </tr>
        </thead>
        <tbody>
          <tr class="header-row"><th colspan="{len(all_years)+1}" style="text-align:left;">ASSETS</th></tr>
          <tr><td>Cash & Equivalents</td>{''.join(f'<td>{v:,.1f}</td>' for v in m.balance_sheet.cash)}</tr>
          <tr><td>Accounts Receivable</td>{''.join(f'<td>{v:,.1f}</td>' for v in m.balance_sheet.receivables)}</tr>
          <tr><td>Inventory</td>{''.join(f'<td>{v:,.1f}</td>' for v in m.balance_sheet.inventory)}</tr>
          <tr><td>Net Fixed Assets (PP&E and Intangibles)</td>{''.join(f'<td>{v:,.1f}</td>' for v in m.balance_sheet.net_fixed_assets)}</tr>
          <tr><td>Goodwill, Investments & Other Assets</td>{''.join(f'<td>{v:,.1f}</td>' for v in m.balance_sheet.other_assets)}</tr>
          <tr class="total-row"><td>TOTAL ASSETS</td>{''.join(f'<td>{v:,.1f}</td>' for v in m.balance_sheet.total_assets)}</tr>
          <tr class="header-row"><th colspan="{len(all_years)+1}" style="text-align:left;">LIABILITIES & SHAREHOLDERS EQUITY</th></tr>
          <tr><td>Accounts Payable</td>{''.join(f'<td>{v:,.1f}</td>' for v in m.balance_sheet.payables)}</tr>
          <tr><td>Other Liabilities</td>{''.join(f'<td>{v:,.1f}</td>' for v in m.balance_sheet.other_liabilities)}</tr>
          <tr><td>Total Debt</td>{''.join(f'<td>{v:,.1f}</td>' for v in m.balance_sheet.debt)}</tr>
          <tr><td>Share Capital</td>{''.join(f'<td>{v:,.1f}</td>' for v in m.balance_sheet.share_capital)}</tr>
          <tr><td>Retained Earnings</td>{''.join(f'<td>{v:,.1f}</td>' for v in m.balance_sheet.retained_earnings)}</tr>
          <tr class="total-row"><td>TOTAL LIABILITIES & EQUITY</td>{''.join(f'<td>{v:,.1f}</td>' for v in m.balance_sheet.total_liabilities_equity)}</tr>
          <tr style="background: rgba(52, 211, 153, 0.1); font-weight: 700; color: var(--accent-green);">
            <td>BALANCE CHECK (Must be 0.00)</td>
            {''.join(f'<td>{v:,.2f}</td>' for v in m.balance_sheet.balance_check)}
          </tr>
        </tbody>
      </table>
    </div>
  </div>

  <!-- TAB 3: Cash Flow -->
  <div id="tab-cf" class="tab-content">
    <div class="table-wrapper">
      <table>
        <thead>
          <tr class="header-row">
            <th>Cash Flow Statement ({meta.currency_unit})</th>
            {''.join(f'<th>{yr}</th>' for yr in meta.projection_years)}
          </tr>
        </thead>
        <tbody>
          <tr class="header-row"><th colspan="{len(meta.projection_years)+1}" style="text-align:left;">OPERATING ACTIVITIES</th></tr>
          <tr><td>Net Profit (PAT)</td>{''.join(f'<td>{v:,.1f}</td>' for v in m.cash_flow.net_profit)}</tr>
          <tr><td>Add: Depreciation</td>{''.join(f'<td>{v:,.1f}</td>' for v in m.cash_flow.depreciation_addback)}</tr>
          <tr><td>Less: Increase in Working Capital, net of Other Liabilities</td>{''.join(f'<td>{v:,.1f}</td>' for v in m.cash_flow.change_in_nwc)}</tr>
          <tr class="total-row"><td>Cash Flow from Operations (CFO)</td>{''.join(f'<td>{v:,.1f}</td>' for v in m.cash_flow.cash_from_operations)}</tr>
          <tr class="header-row"><th colspan="{len(meta.projection_years)+1}" style="text-align:left;">INVESTING ACTIVITIES</th></tr>
          <tr><td>Capital Expenditures (Capex)</td>{''.join(f'<td>{v:,.1f}</td>' for v in m.cash_flow.capex)}</tr>
          <tr class="total-row"><td>Cash Flow from Investing (CFI)</td>{''.join(f'<td>{v:,.1f}</td>' for v in m.cash_flow.cash_from_investing)}</tr>
          <tr class="header-row"><th colspan="{len(meta.projection_years)+1}" style="text-align:left;">FINANCING ACTIVITIES</th></tr>
          <tr><td>Debt Repayments</td>{''.join(f'<td>{v:,.1f}</td>' for v in m.cash_flow.debt_repayment)}</tr>
          <tr><td>Dividends Paid</td>{''.join(f'<td>{v:,.1f}</td>' for v in m.cash_flow.dividends_paid)}</tr>
          <tr class="total-row"><td>Cash Flow from Financing (CFF)</td>{''.join(f'<td>{v:,.1f}</td>' for v in m.cash_flow.cash_from_financing)}</tr>
          <tr class="highlight-row"><td>NET CHANGE IN CASH</td>{''.join(f'<td>{v:,.1f}</td>' for v in m.cash_flow.net_change_in_cash)}</tr>
          <tr><td>Opening Cash Balance</td>{''.join(f'<td>{v:,.1f}</td>' for v in m.cash_flow.opening_cash)}</tr>
          <tr class="total-row"><td>CLOSING CASH BALANCE</td>{''.join(f'<td>{v:,.1f}</td>' for v in m.cash_flow.closing_cash)}</tr>
        </tbody>
      </table>
    </div>
  </div>

  <!-- TAB 4: Schedules -->
  <div id="tab-schedules" class="tab-content">
    <div class="table-wrapper">
      <h3 style="margin-bottom: 12px; font-size: 15px;">Working Capital Schedule</h3>
      <table>
        <thead>
          <tr class="header-row">
            <th>Working Capital Drivers & Balances</th>
            {''.join(f'<th>{yr}</th>' for yr in all_years)}
          </tr>
        </thead>
        <tbody>
          <tr><td>Receivable Days (DSO)</td>{''.join(f'<td>{v:.0f}</td>' for v in m.working_capital.receivable_days)}</tr>
          <tr><td>Inventory Days (DIO)</td>{''.join(f'<td>{v:.0f}</td>' for v in m.working_capital.inventory_days)}</tr>
          <tr><td>Payable Days (DPO)</td>{''.join(f'<td>{v:.0f}</td>' for v in m.working_capital.payable_days)}</tr>
          <tr class="highlight-row"><td>Accounts Receivable</td>{''.join(f'<td>{v:,.1f}</td>' for v in m.working_capital.receivables)}</tr>
          <tr class="highlight-row"><td>Inventory</td>{''.join(f'<td>{v:,.1f}</td>' for v in m.working_capital.inventory)}</tr>
          <tr class="highlight-row"><td>Accounts Payable</td>{''.join(f'<td>{v:,.1f}</td>' for v in m.working_capital.payables)}</tr>
          <tr class="total-row"><td>Net Working Capital (NWC)</td>{''.join(f'<td>{v:,.1f}</td>' for v in m.working_capital.net_working_capital)}</tr>
        </tbody>
      </table>
    </div>

    <div class="table-wrapper">
      <h3 style="margin-bottom: 12px; font-size: 15px;">Fixed Assets & PP&E Roll-Forward</h3>
      <table>
        <thead>
          <tr class="header-row">
            <th>Fixed Assets Schedule</th>
            {''.join(f'<th>{yr}</th>' for yr in meta.projection_years)}
          </tr>
        </thead>
        <tbody>
          <tr><td>Opening Net Block</td>{''.join(f'<td>{v:,.1f}</td>' for v in m.fixed_assets.opening_net_block)}</tr>
          <tr><td>Add: Capex</td>{''.join(f'<td>+{v:,.1f}</td>' for v in m.fixed_assets.capex)}</tr>
          <tr><td>Less: Depreciation</td>{''.join(f'<td>-{v:,.1f}</td>' for v in m.fixed_assets.depreciation)}</tr>
          <tr class="total-row"><td>Closing Net Block</td>{''.join(f'<td>{v:,.1f}</td>' for v in m.fixed_assets.closing_net_block)}</tr>
        </tbody>
      </table>
    </div>

    <div class="table-wrapper">
      <h3 style="margin-bottom: 12px; font-size: 15px;">Debt & Interest Schedule</h3>
      <table>
        <thead>
          <tr class="header-row">
            <th>Debt Schedule</th>
            {''.join(f'<th>{yr}</th>' for yr in meta.projection_years)}
          </tr>
        </thead>
        <tbody>
          <tr><td>Opening Debt Balance</td>{''.join(f'<td>{v:,.1f}</td>' for v in m.debt_schedule.opening_debt)}</tr>
          <tr><td>Scheduled Repayment</td>{''.join(f'<td>-{v:,.1f}</td>' for v in m.debt_schedule.repayment)}</tr>
          <tr class="total-row"><td>Closing Debt Balance</td>{''.join(f'<td>{v:,.1f}</td>' for v in m.debt_schedule.closing_debt)}</tr>
          <tr><td>Average Debt Balance</td>{''.join(f'<td>{v:,.1f}</td>' for v in m.debt_schedule.average_debt)}</tr>
          <tr class="highlight-row"><td>Interest Expense</td>{''.join(f'<td>{v:,.1f}</td>' for v in m.debt_schedule.interest_expense)}</tr>
        </tbody>
      </table>
    </div>
  </div>

  <!-- TAB 5: DCF & Valuation -->
  <div id="tab-dcf" class="tab-content">
    <div class="table-wrapper">
      <h3 style="margin-bottom: 12px; font-size: 15px;">Unlevered Free Cash Flow (FCFF)</h3>
      <table>
        <thead>
          <tr class="header-row">
            <th>FCFF Components</th>
            {''.join(f'<th>{yr}</th>' for yr in meta.projection_years)}
          </tr>
        </thead>
        <tbody>
          <tr><td>EBIT</td>{''.join(f'<td>{v:,.1f}</td>' for v in dcf.ebit)}</tr>
          <tr><td>Tax on EBIT ({dcf.wacc_details.tax_rate*100:.2f}%)</td>{''.join(f'<td>({v:,.1f})</td>' for v in dcf.tax_on_ebit)}</tr>
          <tr class="highlight-row"><td>NOPAT</td>{''.join(f'<td>{v:,.1f}</td>' for v in dcf.nopat)}</tr>
          <tr><td>Add: Depreciation</td>{''.join(f'<td>+{v:,.1f}</td>' for v in dcf.depreciation_addback)}</tr>
          <tr><td>Less: Capex</td>{''.join(f'<td>-{v:,.1f}</td>' for v in dcf.capex_deduction)}</tr>
          <tr><td>Less: Increase in NWC, net of Other Liabilities</td>{''.join(f'<td>{-v:+,.1f}</td>' for v in dcf.delta_nwc_deduction)}</tr>
          <tr class="total-row"><td>Free Cash Flow to Firm (FCFF)</td>{''.join(f'<td>{v:,.1f}</td>' for v in dcf.fcff)}</tr>
          <tr><td>Discount Factor (WACC = {dcf.wacc*100:.1f}%)</td>{''.join(f'<td>{v:.3f}</td>' for v in dcf.discount_factors)}</tr>
          <tr class="highlight-row"><td>Present Value of FCFF</td>{''.join(f'<td>{v:,.1f}</td>' for v in dcf.pv_fcff)}</tr>
        </tbody>
      </table>
    </div>

    <!-- Valuation Summary Table -->
    <div class="grid-2">
      <div class="table-wrapper">
        <h3 style="margin-bottom: 12px; font-size: 15px;">DCF Valuation Bridge</h3>
        <table>
          <tbody>
            <tr><td>Cumulative PV of 5-Yr FCFF</td><td style="font-weight:700;">{dcf.sum_pv_fcff:,.1f}</td></tr>
            <tr><td>Free Cash Flow, First Year After the Forecast</td><td>{dcf.first_cash_flow_after_forecast:,.1f}</td></tr>
            <tr><td>Terminal Value (Gordon Growth @ {dcf.terminal_growth_rate*100:.1f}%)</td><td>{dcf.terminal_value_gordon:,.1f}</td></tr>
            <tr><td>Present Value of Terminal Value</td><td style="font-weight:700;">{dcf.pv_terminal_value_gordon:,.1f}</td></tr>
            <tr class="total-row"><td>ENTERPRISE VALUE</td><td>{dcf.enterprise_value:,.1f}</td></tr>
            <tr><td>Less: Total Debt ({last_reported})</td><td>-{dcf.base_debt:,.1f}</td></tr>
            <tr><td>Add: Cash & Cash Eq. ({last_reported})</td><td>+{dcf.base_cash:,.1f}</td></tr>
            <tr class="total-row"><td>IMPLIED EQUITY VALUE</td><td>{dcf.equity_value:,.1f}</td></tr>
            <tr><td>Shares Outstanding</td><td>{dcf.shares_outstanding:.1f} {meta.shares_unit}</td></tr>
            <tr class="total-row" style="background: rgba(52, 211, 153, 0.15); color: var(--accent-green); font-size: 16px;">
              <td>IMPLIED VALUE PER SHARE</td>
              <td>{meta.currency.value} {dcf.value_per_share:.0f}</td>
            </tr>
          </tbody>
        </table>
      </div>

      <!-- Trading Comps & LBO Summary -->
      <div class="table-wrapper">
        <h3 style="margin-bottom: 12px; font-size: 15px;">Alternative Valuation Methodologies</h3>
        <table>
          <tbody>
            <tr class="header-row"><th colspan="2" style="text-align:left;">{"TRADING COMPS (INDUSTRY MULTIPLE)" if comps.basis == "industry" else "TRADING COMPS (PEERS)"}</th></tr>
            <tr><td>EV/EBITDA Multiple</td><td>{(f"{comps.ev_ebitda_stats.median:.1f}x" if comps.ev_ebitda_stats.median else "—")}</td></tr>
            <tr><td>P/E Multiple</td><td>{(f"{comps.p_e_stats.median:.1f}x" if comps.p_e_stats.median else "—")}</td></tr>
            <tr><td>Comps Implied Share Price</td><td style="font-weight:700; color:var(--accent-blue);">{(f"{meta.currency.value} {comps.implied_price_per_share:.0f}" if comps.basis != "unavailable" else "—")}</td></tr>
            <tr><td>Multiple Source</td><td>{html_lib.escape(comps.basis_note) if comps.basis_note else "Supplied peer set"}</td></tr>
            <tr class="header-row"><th colspan="2" style="text-align:left;">LBO SPONSOR SCREENING (5-YR HOLD)</th></tr>
            <tr><td>Entry / Exit Multiple</td><td>{lbo.entry_enterprise_value / (m.income_statement.ebitda[2] if len(m.income_statement.ebitda)>2 else 1):.1f}x</td></tr>
            <tr><td>Sponsor Equity Invested</td><td>{lbo.sponsor_equity_invested:,.1f}</td></tr>
            <tr><td>Ending Sponsor Equity Value</td><td>{lbo.exit_sponsor_equity:,.1f}</td></tr>
            <tr><td>Cash-on-Cash Return (MoIC)</td><td style="font-weight:700;">{lbo.moic:.2f}x</td></tr>
            <tr class="total-row" style="color: var(--accent-purple);">
              <td>Sponsor Projected IRR</td>
              <td>{lbo.irr*100:.1f}%</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
    {rate_sources}
  </div>

  <!-- TAB 6: Simulation & Sensitivity -->
  <div id="tab-sim" class="tab-content">
    <div class="grid-2">
      <!-- 2D Sensitivity Table -->
      <div class="table-wrapper">
        <h3 style="margin-bottom: 12px; font-size: 15px;">2-Way Sensitivity: WACC vs Terminal Growth Rate</h3>
        <table class="heatmap-table">
          <thead>
            <tr>
              <th style="text-align:left;">WACC \\ Growth</th>
              {''.join(f'<th>{g*100:.1f}%</th>' for g in sens.col_values)}
            </tr>
          </thead>
          <tbody>
            {''.join(f'<tr><td style="font-weight:700; text-align:left;">{w*100:.1f}%</td>' + ''.join(_heat_cell(val) for val in row) + '</tr>' for w, row in zip(sens.row_values, sens.matrix))}
          </tbody>
        </table>
        <p style="font-size: 11px; color: var(--text-muted); margin-top: 8px;">The centre cell is the base case, {meta.currency.value} {sens.center_value:.0f} per share.</p>
      </div>

      <!-- Monte Carlo Simulation Stats -->
      <div class="table-wrapper">
        <h3 style="margin-bottom: 12px; font-size: 15px;">Monte Carlo Stochastic Simulation (10,000 Runs)</h3>
        <table>
          <tbody>
            <tr><td>Simulation Runs</td><td>{mc.iterations:,}</td></tr>
            <tr><td>Mean Implied Share Price</td><td style="font-weight:700;">{meta.currency.value} {mc.mean_price:.0f}</td></tr>
            <tr><td>Median Implied Share Price</td><td style="font-weight:700;">{meta.currency.value} {mc.median_price:.0f}</td></tr>
            <tr><td>Standard Deviation</td><td>{meta.currency.value} {mc.std_dev:.1f}</td></tr>
            <tr><td>5th Percentile (95% Value at Risk)</td><td style="color:var(--accent-red); font-weight:700;">{meta.currency.value} {mc.pct_5:.0f}</td></tr>
            <tr><td>25th Percentile</td><td>{meta.currency.value} {mc.pct_25:.0f}</td></tr>
            <tr><td>75th Percentile</td><td>{meta.currency.value} {mc.pct_75:.0f}</td></tr>
            <tr><td>95th Percentile</td><td style="color:var(--accent-green); font-weight:700;">{meta.currency.value} {mc.pct_95:.0f}</td></tr>
            <tr class="total-row" style="background: rgba(56, 189, 248, 0.15); color: var(--accent-blue);">
              <td>Probability of Undervaluation</td>
              <td>{mc.prob_undervalued:.1f}%</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <div class="chart-box">
      <div class="chart-title">Monte Carlo Price Distribution ({mc.iterations:,} simulations)</div>
      {mc_histogram_svg}
    </div>

    <!-- Scenario Comparison Table -->
    <div class="table-wrapper">
      <h3 style="margin-bottom: 12px; font-size: 15px;">Scenario Manager Comparison</h3>
      <table>
        <thead>
          <tr class="header-row">
            <th>Scenario</th>
            <th>Probability</th>
            <th>Revenue CAGR</th>
            <th>Terminal EBITDA</th>
            <th>WACC</th>
            <th>Implied Per Share</th>
            <th>Variance vs Base</th>
          </tr>
        </thead>
        <tbody>
          {''.join(f'<tr><td style="text-align:left; font-weight:700;">{sc.scenario_type.value}</td><td>{sc.probability*100:.0f}%</td><td>{sc.revenue_cagr*100:.1f}%</td><td>{sc.terminal_ebitda:,.1f}</td><td>{sc.wacc*100:.1f}%</td><td style="font-weight:700; color:var(--accent-green);">{meta.currency.value} {sc.value_per_share:.0f}</td><td>{"+" if sc.value_per_share >= dcf.value_per_share else ""}{((sc.value_per_share/dcf.value_per_share)-1)*100:.1f}%</td></tr>' for sc in scenarios.scenarios)}
          <tr class="total-row">
            <td style="text-align:left;">Probability-Weighted Expected Value</td>
            <td>100%</td>
            <td colspan="3"></td>
            <td style="color: var(--accent-blue); font-size: 15px;">{meta.currency.value} {scenarios.expected_value_per_share:.0f}</td>
            <td>{"+" if scenarios.expected_value_per_share >= dcf.value_per_share else ""}{((scenarios.expected_value_per_share/dcf.value_per_share)-1)*100:.1f}%</td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>

  <!-- TAB 7: Accounting Checks -->
  <div id="tab-audit" class="tab-content">
    <div class="table-wrapper">
      <h3 style="margin-bottom: 12px; font-size: 15px;">Automatic checks run by the software. This is not an audit.</h3>
      <ul class="audit-list">
        {''.join(f'<li class="audit-item"><div><strong>{chk.name}</strong><br><span style="font-size:11px; color:var(--text-muted);">{chk.details}</span></div><div>{'<span class="pass-tag">✓ PASSED' if chk.passed else '<span class="fail-tag">✗ FAILED'}</span> (Max Err: {chk.max_discrepancy:.2e})</div></li>' for chk in audit.checks)}
      </ul>
    </div>
  </div>

  <!-- Footer -->
  <div class="footer">
    <p>Automated Financial Modeling & Valuation Engine &bull; Production Release 1.0.0</p>
  </div>
</div>

<script>
function switchTab(tabId) {{
  document.querySelectorAll('.tab-content').forEach(el => el.classList.remove('active'));
  document.querySelectorAll('.tab-btn').forEach(el => el.classList.remove('active'));
  document.getElementById(tabId).classList.add('active');
  event.target.classList.add('active');
}}
</script>

</body>
</html>"""
        return html
