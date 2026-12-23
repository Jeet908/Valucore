# Accounting Checks Benchmark Report

> **Evaluation Timestamp**: `2026-12-23T13:09:13.850292+00:00`  
> **Benchmark Version**: `v2.0.0`  
> **Result**: 18 of 18 accounting checks passed. These are automatic checks by the software, not an audit.  

---

## 1. Summary

The benchmark builds a model for one sample company under each of **India Ind AS / Schedule III**, **US GAAP** and **UK / EU IFRS**, and runs the six accounting checks on it. The LLM column holds example figures typed into the script: no LLM was run.

| Measure | ValuCore Engine | Generic LLM (example figures, not measured) |
| :--- | :---: | :---: |
| **Balance Sheet Max Discrepancy** | `0.000000e+00` | `~0.185` |
| **Accounting checks passed** | 18 of 18 | 5 of 18 |
| **Average Solve Latency** | `2.59 ms` | `2916.67 ms` |

---

## 2. Multi-Standard Accounting Regime Breakdown

### India Ind AS / Schedule III (Ind AS (Schedule III Division II))
- **Sector / Test Bed**: Indian FMCG & Agribusiness (INR Crores)
- **Currency & Denomination**: INR Crores (8 years checked)
- **DCF Fair Value**: INR 266.57 (WACC: 11.59%, Enterprise Value: INR 2636.17 Crores)

| Check | Discrepancy | Result |
| :--- | :---: | :---: |
| Balance Sheet Balance Identity | `0.000000e+00` | ✅ PASS |
| Cash Flow Roll-Forward Identity | `0.000000e+00` | ✅ PASS |
| Retained Earnings Roll-Forward | `0.000000e+00` | ✅ PASS |
| Fixed Assets Net Block Roll-Forward | `0.000000e+00` | ✅ PASS |
| Debt Amortization Roll-Forward | `0.000000e+00` | ✅ PASS |
| Working Capital Change Reconciliation | `0.000000e+00` | ✅ PASS |

Solved in `3.94 ms`.

### US GAAP (US GAAP (FASB ASC 606))
- **Sector / Test Bed**: Enterprise Cloud & SaaS (USD Millions)
- **Currency & Denomination**: USD Millions (8 years checked)
- **DCF Fair Value**: USD 137.25 (WACC: 10.78%, Enterprise Value: USD 3281.16 Millions)

| Check | Discrepancy | Result |
| :--- | :---: | :---: |
| Balance Sheet Balance Identity | `0.000000e+00` | ✅ PASS |
| Cash Flow Roll-Forward Identity | `0.000000e+00` | ✅ PASS |
| Retained Earnings Roll-Forward | `0.000000e+00` | ✅ PASS |
| Fixed Assets Net Block Roll-Forward | `0.000000e+00` | ✅ PASS |
| Debt Amortization Roll-Forward | `0.000000e+00` | ✅ PASS |
| Working Capital Change Reconciliation | `0.000000e+00` | ✅ PASS |

Solved in `1.68 ms`.

### UK / EU IFRS (IFRS (IAS 1 / IAS 7 / IFRS 15))
- **Sector / Test Bed**: Heavy Industrial & Aerospace (GBP/EUR Millions)
- **Currency & Denomination**: GBP Millions (8 years checked)
- **DCF Fair Value**: GBP 20.11 (WACC: 9.07%, Enterprise Value: GBP 451.59 Millions)

| Check | Discrepancy | Result |
| :--- | :---: | :---: |
| Balance Sheet Balance Identity | `0.000000e+00` | ✅ PASS |
| Cash Flow Roll-Forward Identity | `0.000000e+00` | ✅ PASS |
| Retained Earnings Roll-Forward | `0.000000e+00` | ✅ PASS |
| Fixed Assets Net Block Roll-Forward | `0.000000e+00` | ✅ PASS |
| Debt Amortization Roll-Forward | `0.000000e+00` | ✅ PASS |
| Working Capital Change Reconciliation | `0.000000e+00` | ✅ PASS |

Solved in `2.16 ms`.

---

## 3. The Six Accounting Checks

1. **Balance Sheet Identity**: Total Assets $\equiv$ Total Liabilities + Total Shareholders' Equity in every year.
2. **Cash Flow Roll-Forward**: Ending Cash $\equiv$ Opening Cash + Net Cash Flow from Operating, Investing, and Financing activities.
3. **Retained Earnings Roll-Forward**: Ending Retained Earnings $\equiv$ Opening Retained Earnings + Profit After Tax (PAT) - Dividends Paid.
4. **Fixed Assets Net Block Roll-Forward**: Ending PP&E $\equiv$ Opening PP&E + Capex - Depreciation.
5. **Debt Amortization Schedule**: Ending Debt $\equiv$ Opening Debt - Principal Repayments + New Borrowings.
6. **Working Capital Schedule**: $\Delta\text{NWC} \equiv \text{NWC}_t - \text{NWC}_{t-1}$, rigorously coupling DSO, DIO, and DPO.

---

## 4. How to Reproduce in 10 Seconds

Clone the repository and run the standalone benchmark suite:
```bash
git clone https://github.com/Jeet908/automated-financial-engine.git
cd automated-financial-engine
python benchmarks/run_benchmark.py
```

The report and raw data are output to `benchmarks/BENCHMARK_REPORT.md` and `benchmarks/benchmark_results.json`.

---
ValuCore &middot; Quantitative Financial Engineering & Sovereign Financial Intelligence