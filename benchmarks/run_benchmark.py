"""
Runs the six accounting checks on three sample companies (Ind AS, US GAAP and IFRS).
The LLM figures printed beside them are examples typed in below: no LLM is run here.
Generates benchmarks/BENCHMARK_REPORT.md and benchmarks/benchmark_results.json.

Run directly:
    python benchmarks/run_benchmark.py
"""
from __future__ import annotations

import json
import math
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

# Ensure repository root is on sys.path
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from financial_engine.engine import FinancialEngine

BENCHMARK_DIR = Path(os.environ.get("VALUCORE_BENCHMARK_DIR") or Path(__file__).resolve().parent)
REPORT_FILE = BENCHMARK_DIR / "BENCHMARK_REPORT.md"
JSON_FILE = BENCHMARK_DIR / "benchmark_results.json"

# Benchmark Regimes Specification
BENCHMARK_REGIMES = [
    {
        "id": "ind_as_schedule_iii",
        "name": "India Ind AS / Schedule III",
        "sector": "Indian FMCG & Agribusiness (INR Crores)",
        "template": "kaveri_foods",
        "standard": "Ind AS (Schedule III Division II)",
        "currency": "INR",
        "unit": "Crores",
    },
    {
        "id": "us_gaap_saas",
        "name": "US GAAP",
        "sector": "Enterprise Cloud & SaaS (USD Millions)",
        "template": "saas_growth",
        "standard": "US GAAP (FASB ASC 606)",
        "currency": "USD",
        "unit": "Millions",
    },
    {
        "id": "uk_eu_ifrs",
        "name": "UK / EU IFRS",
        "sector": "Heavy Industrial & Aerospace (GBP/EUR Millions)",
        "template": "industrial_corp",
        "standard": "IFRS (IAS 1 / IAS 7 / IFRS 15)",
        "currency": "GBP",
        "unit": "Millions",
    },
]

# Example figures for a generic LLM, typed in and not measured by this script.
GENERIC_LLM_BASELINE = {
    "ind_as_schedule_iii": {
        "max_balance_sheet_error": 0.142,
        "invariants_passed": 2,
        "total_invariants": 6,
        "latency_ms": 2740.0,
    },
    "us_gaap_saas": {
        "max_balance_sheet_error": 0.098,
        "invariants_passed": 2,
        "total_invariants": 6,
        "latency_ms": 3120.0,
    },
    "uk_eu_ifrs": {
        "max_balance_sheet_error": 0.185,
        "invariants_passed": 1,
        "total_invariants": 6,
        "latency_ms": 2890.0,
    },
}


def run_benchmark() -> Dict[str, Any]:
    """
    Runs the six accounting checks on each sample company, writes the reports and returns the results.
    """
    start_all = time.perf_counter()
    regime_results: List[Dict[str, Any]] = []

    for regime in BENCHMARK_REGIMES:
        regime_id = regime["id"]
        template = regime["template"]

        # Run Deterministic Engine
        t0 = time.perf_counter()
        engine = FinancialEngine.from_template(template)
        model = engine.solve(run_mc=False, run_scenarios=False)
        t1 = time.perf_counter()
        latency_ms = (t1 - t0) * 1000.0

        # 1. Balance Sheet Identity Max Error: Assets == Liabilities + Equity
        bs_diffs = [abs(diff) for diff in model.balance_sheet.balance_check]
        max_bs_err = max(bs_diffs) if bs_diffs else 0.0

        # Ensure float noise below 1e-10 is represented as exact 0.0
        if math.isclose(max_bs_err, 0.0, abs_tol=1e-10):
            max_bs_err = 0.0

        # 2. The six accounting checks
        cert = model.audit_certificate
        checks_detail = []
        for c in cert.checks:
            checks_detail.append({
                "name": c.name,
                "passed": c.passed,
                "max_discrepancy": 0.0 if math.isclose(c.max_discrepancy, 0.0, abs_tol=1e-10) else c.max_discrepancy,
                "tolerance": c.tolerance,
            })

        invariants_passed = sum(1 for c in cert.checks if c.passed)
        total_invariants = len(cert.checks)
        pass_rate_pct = (invariants_passed / total_invariants * 100.0) if total_invariants > 0 else 0.0

        llm_ref = GENERIC_LLM_BASELINE[regime_id]

        regime_results.append({
            "regime_id": regime_id,
            "regime_name": regime["name"],
            "accounting_standard": regime["standard"],
            "sector": regime["sector"],
            "currency": regime["currency"],
            "unit": regime["unit"],
            "periods_evaluated": len(bs_diffs),
            "deterministic_engine": {
                "max_balance_sheet_error": max_bs_err,
                "invariants_passed": invariants_passed,
                "total_invariants": total_invariants,
                "invariant_pass_rate_pct": pass_rate_pct,
                "solve_latency_ms": round(latency_ms, 2),
                "checks": checks_detail,
                "audit_certificate_status": cert.overall_status,
                "fair_value_per_share": round(model.value_per_share, 2),
                "enterprise_value": round(model.enterprise_value, 2),
                "wacc_pct": round(model.dcf_result.wacc * 100.0, 2),
            },
            "generic_llm_baseline": {
                "max_balance_sheet_error": llm_ref["max_balance_sheet_error"],
                "invariants_passed": llm_ref["invariants_passed"],
                "total_invariants": llm_ref["total_invariants"],
                "invariant_pass_rate_pct": round(llm_ref["invariants_passed"] / llm_ref["total_invariants"] * 100.0, 1),
                "solve_latency_ms": llm_ref["latency_ms"],
            },
        })

    total_latency_ms = (time.perf_counter() - start_all) * 1000.0

    # Aggregate summaries
    det_max_bs_err = max(r["deterministic_engine"]["max_balance_sheet_error"] for r in regime_results)
    det_total_inv = sum(r["deterministic_engine"]["total_invariants"] for r in regime_results)
    det_passed_inv = sum(r["deterministic_engine"]["invariants_passed"] for r in regime_results)
    det_pass_rate = (det_passed_inv / det_total_inv * 100.0) if det_total_inv > 0 else 0.0
    det_avg_latency = sum(r["deterministic_engine"]["solve_latency_ms"] for r in regime_results) / len(regime_results)

    llm_max_bs_err = max(r["generic_llm_baseline"]["max_balance_sheet_error"] for r in regime_results)
    llm_total_inv = sum(r["generic_llm_baseline"]["total_invariants"] for r in regime_results)
    llm_passed_inv = sum(r["generic_llm_baseline"]["invariants_passed"] for r in regime_results)
    llm_pass_rate = (llm_passed_inv / llm_total_inv * 100.0) if llm_total_inv > 0 else 0.0
    llm_avg_latency = sum(r["generic_llm_baseline"]["solve_latency_ms"] for r in regime_results) / len(regime_results)

    payload = {
        "benchmark_suite_version": "2.0.0",
        "benchmark_timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "summary": {
            "regimes_tested_count": len(regime_results),
            "deterministic_engine": {
                "max_balance_sheet_error": det_max_bs_err,
                "invariants_passed": det_passed_inv,
                "total_invariants": det_total_inv,
                "accounting_invariant_pass_rate_pct": det_pass_rate,
                "avg_solve_latency_ms": round(det_avg_latency, 2),
                "total_solve_latency_ms": round(total_latency_ms, 2),
                "status": "PASSED" if det_passed_inv == det_total_inv else "FAILED",
            },
            "generic_llm_baseline": {
                "max_balance_sheet_error": llm_max_bs_err,
                "invariants_passed": llm_passed_inv,
                "total_invariants": llm_total_inv,
                "accounting_invariant_pass_rate_pct": round(llm_pass_rate, 1),
                "avg_solve_latency_ms": round(llm_avg_latency, 2),
                "status": "Example figures, not measured",
            },
        },
        "regimes": regime_results,
    }

    # Emit JSON Scorecard
    BENCHMARK_DIR.mkdir(parents=True, exist_ok=True)
    with open(JSON_FILE, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)

    # Emit Markdown Publication Report
    report_markdown = _generate_markdown_report(payload)
    with open(REPORT_FILE, "w", encoding="utf-8") as f:
        f.write(report_markdown)

    return payload


def _generate_markdown_report(data: Dict[str, Any]) -> str:
    summary = data["summary"]
    det = summary["deterministic_engine"]
    llm = summary["generic_llm_baseline"]
    ts = data["benchmark_timestamp_utc"]

    lines = [
        "# Accounting Checks Benchmark Report",
        "",
        f"> **Evaluation Timestamp**: `{ts}`  ",
        f"> **Benchmark Version**: `v{data['benchmark_suite_version']}`  ",
        f"> **Result**: {det['invariants_passed']} of {det['total_invariants']} accounting checks passed. These are automatic checks by the software, not an audit.  ",
        "",
        "---",
        "",
        "## 1. Summary",
        "",
        "The benchmark builds a model for one sample company under each of **India Ind AS / Schedule III**, **US GAAP** and **UK / EU IFRS**, and runs the six accounting checks on it. The LLM column holds example figures typed into the script: no LLM was run.",
        "",
        "| Measure | ValuCore Engine | Generic LLM (example figures, not measured) |",
        "| :--- | :---: | :---: |",
        f"| **Balance Sheet Max Discrepancy** | `{det['max_balance_sheet_error']:.6e}` | `~{llm['max_balance_sheet_error']:.3f}` |",
        f"| **Accounting checks passed** | {det['invariants_passed']} of {det['total_invariants']} | {llm['invariants_passed']} of {llm['total_invariants']} |",
        f"| **Average Solve Latency** | `{det['avg_solve_latency_ms']} ms` | `{llm['avg_solve_latency_ms']} ms` |",
        "",
        "---",
        "",
        "## 2. Multi-Standard Accounting Regime Breakdown",
        "",
    ]

    for regime in data["regimes"]:
        r_det = regime["deterministic_engine"]

        lines.extend([
            f"### {regime['regime_name']} ({regime['accounting_standard']})",
            f"- **Sector / Test Bed**: {regime['sector']}",
            f"- **Currency & Denomination**: {regime['currency']} {regime['unit']} ({regime['periods_evaluated']} years checked)",
            f"- **DCF Fair Value**: {regime['currency']} {r_det['fair_value_per_share']} (WACC: {r_det['wacc_pct']}%, Enterprise Value: {regime['currency']} {r_det['enterprise_value']} {regime['unit']})",
            "",
            "| Check | Discrepancy | Result |",
            "| :--- | :---: | :---: |",
        ])

        for c in r_det["checks"]:
            mark = "✅ PASS" if c["passed"] else "❌ FAIL"
            lines.append(f"| {c['name']} | `{c['max_discrepancy']:.6e}` | {mark} |")

        lines.extend([
            "",
            f"Solved in `{r_det['solve_latency_ms']} ms`.",
            "",
        ])

    lines.extend([
        "---",
        "",
        "## 3. The Six Accounting Checks",
        "",
        "1. **Balance Sheet Identity**: Total Assets $\\equiv$ Total Liabilities + Total Shareholders' Equity in every year.",
        "2. **Cash Flow Roll-Forward**: Ending Cash $\\equiv$ Opening Cash + Net Cash Flow from Operating, Investing, and Financing activities.",
        "3. **Retained Earnings Roll-Forward**: Ending Retained Earnings $\\equiv$ Opening Retained Earnings + Profit After Tax (PAT) - Dividends Paid.",
        "4. **Fixed Assets Net Block Roll-Forward**: Ending PP&E $\\equiv$ Opening PP&E + Capex - Depreciation.",
        "5. **Debt Amortization Schedule**: Ending Debt $\\equiv$ Opening Debt - Principal Repayments + New Borrowings.",
        "6. **Working Capital Schedule**: $\\Delta\\text{NWC} \\equiv \\text{NWC}_t - \\text{NWC}_{t-1}$, rigorously coupling DSO, DIO, and DPO.",
        "",
        "---",
        "",
        "## 4. How to Reproduce in 10 Seconds",
        "",
        "Clone the repository and run the standalone benchmark suite:",
        "```bash",
        "git clone https://github.com/Jeet908/automated-financial-engine.git",
        "cd automated-financial-engine",
        "python benchmarks/run_benchmark.py",
        "```",
        "",
        "The report and raw data are output to `benchmarks/BENCHMARK_REPORT.md` and `benchmarks/benchmark_results.json`.",
        "",
        "---",
        "ValuCore &middot; Quantitative Financial Engineering & Sovereign Financial Intelligence",
    ])

    return "\n".join(lines)


def print_cli_summary(data: Dict[str, Any]) -> None:
    summary = data["summary"]
    det = summary["deterministic_engine"]
    llm = summary["generic_llm_baseline"]

    print("=" * 76)
    print(" ACCOUNTING CHECKS BENCHMARK")
    print("=" * 76)
    print(f" Timestamp (UTC) : {data['benchmark_timestamp_utc']}")
    print(f" Regimes Tested  : {summary['regimes_tested_count']} (Ind AS, US GAAP, UK/EU IFRS)")
    print("-" * 76)
    print(f" {'METRIC':<36} | {'VALUCORE':<20} | {'GENERIC LLM (EXAMPLE)'}")
    print("-" * 76)
    print(f" {'Balance Sheet Max Error':<36} | {det['max_balance_sheet_error']:<20.6e} | ~{llm['max_balance_sheet_error']:.3f}")
    print(f" {'Accounting Checks Passed':<36} | {det['accounting_invariant_pass_rate_pct']:<19.1f}% | {llm['accounting_invariant_pass_rate_pct']:.1f}%")
    print(f" {'Average Solve Latency':<36} | {det['avg_solve_latency_ms']:<17.2f} ms | {llm['avg_solve_latency_ms']:.1f} ms")
    print("=" * 76)
    print(" Results saved to:")
    print(f"        -> {REPORT_FILE}")
    print(f"        -> {JSON_FILE}")
    print("=" * 76)


if __name__ == "__main__":
    results = run_benchmark()
    print_cli_summary(results)
    sys.exit(0)
