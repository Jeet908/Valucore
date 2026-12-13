// Prints the calculator's result for a fixed input, for the Python cross-check.
import { privateDcf } from '../../src/portal/static/modules/dcf_calc.js';

export const FIXTURE = {
    baseRevenue: 100, growthPct: 10, ebitdaMarginPct: 20, daPct: 3, capexPct: 4, nwcPct: 10, taxPct: 25,
    riskFreePct: 7, beta: 1, erpPct: 7, premiumPct: 3, costOfDebtPct: 10, debtWeightPct: 20,
    terminalGrowthPct: 5, netDebt: 20, shares: 10,
};

if (process.argv[2] === '--print') {
    process.stdout.write(JSON.stringify({ input: FIXTURE, result: privateDcf(FIXTURE) }));
}
