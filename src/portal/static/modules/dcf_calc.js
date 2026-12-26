/**
 * Simple five-year FCFF DCF for a private company, matching Parvouch's engine
 * conventions: end-of-year discounting, CAPM cost of equity, after-tax cost of
 * debt, Gordon-growth terminal value. Pure functions; no DOM.
 *
 *   FCFF  = EBIT x (1 - tax) + D&A - capex - change in working capital
 *   Ke    = risk-free + beta x equity risk premium + company-specific premium
 *   WACC  = Ke x (1 - Wd) + Kd x (1 - tax) x Wd
 *   TV    = FCFF_last x (1 + g) / (WACC - g)
 *   EV    = sum of FCFF_t / (1 + WACC)^t + TV / (1 + WACC)^n
 */

export const YEARS = 5;
const MIN_SPREAD = 0.005; // WACC must exceed terminal growth by at least 0.5%
export const TERMINAL_SHARE_WARNING = 0.75;

const PERCENT_FIELDS = {
    growthPct: ['Revenue growth', -50, 100],
    ebitdaMarginPct: ['EBITDA margin', -50, 90],
    daPct: ['Depreciation (% of revenue)', 0, 50],
    capexPct: ['Capex (% of revenue)', 0, 80],
    nwcPct: ['Working capital (% of revenue)', -50, 100],
    taxPct: ['Tax rate', 0, 60],
    riskFreePct: ['Risk-free rate', 0, 20],
    erpPct: ['Equity risk premium', 0, 20],
    premiumPct: ['Company-specific premium', 0, 30],
    costOfDebtPct: ['Pre-tax cost of debt', 0, 40],
    debtWeightPct: ['Debt weight', 0, 90],
    terminalGrowthPct: ['Terminal growth', -5, 10],
};

function read(inputs, key, label, min, max) {
    const value = Number(inputs[key]);
    if (inputs[key] === undefined || inputs[key] === '' || !Number.isFinite(value)) {
        throw new Error(`${label}: enter a number.`);
    }
    if (value < min || value > max) throw new Error(`${label} must be between ${min} and ${max}.`);
    return value;
}

/** Cost of capital from its building blocks (all rates as decimals). */
export function costOfCapital(inputs) {
    const p = (key) => read(inputs, key, ...PERCENT_FIELDS[key]) / 100;
    const beta = read(inputs, 'beta', 'Beta', 0, 5);
    const tax = p('taxPct');
    const ke = p('riskFreePct') + beta * p('erpPct') + p('premiumPct');
    const wd = p('debtWeightPct');
    const kdAfterTax = p('costOfDebtPct') * (1 - tax);
    return { ke, kdAfterTax, wacc: ke * (1 - wd) + kdAfterTax * wd, tax };
}

/** Year-by-year projection and free cash flow to the firm. */
export function projectFcff(inputs, tax) {
    const p = (key) => read(inputs, key, ...PERCENT_FIELDS[key]) / 100;
    const baseRevenue = read(inputs, 'baseRevenue', 'Latest year revenue', 0.000001, Number.MAX_SAFE_INTEGER);
    const growth = p('growthPct');
    const margin = p('ebitdaMarginPct');
    const da = p('daPct');
    const capex = p('capexPct');
    const nwc = p('nwcPct');
    const rows = [];
    let previousRevenue = baseRevenue;
    for (let year = 1; year <= YEARS; year += 1) {
        const revenue = previousRevenue * (1 + growth);
        const ebitda = revenue * margin;
        const depreciation = revenue * da;
        const ebit = ebitda - depreciation;
        const nopat = ebit * (1 - tax);
        const capexAmount = revenue * capex;
        const workingCapitalChange = (revenue - previousRevenue) * nwc;
        const fcff = nopat + depreciation - capexAmount - workingCapitalChange;
        rows.push({ year, revenue, ebitda, ebit, nopat, depreciation, capex: capexAmount, workingCapitalChange, fcff });
        previousRevenue = revenue;
    }
    return rows;
}

/** Full valuation. Amounts in one unit; shares as a count in the same scale. */
export function privateDcf(inputs) {
    const { ke, kdAfterTax, wacc, tax } = costOfCapital(inputs);
    const g = read(inputs, 'terminalGrowthPct', ...PERCENT_FIELDS.terminalGrowthPct) / 100;
    if (wacc - g < MIN_SPREAD) {
        throw new Error(`Terminal growth (${(g * 100).toFixed(2)}%) must be at least 0.5% below the discount rate (${(wacc * 100).toFixed(2)}%).`);
    }
    const netDebt = read(inputs, 'netDebt', 'Net debt (debt less cash)', -Number.MAX_SAFE_INTEGER, Number.MAX_SAFE_INTEGER);
    const shares = read(inputs, 'shares', 'Number of equity shares', 0.000001, Number.MAX_SAFE_INTEGER);
    const rows = projectFcff(inputs, tax).map((row) => {
        const discountFactor = 1 / (1 + wacc) ** row.year;
        return { ...row, discountFactor, presentValue: row.fcff * discountFactor };
    });
    const lastFcff = rows[rows.length - 1].fcff;
    const terminalValue = (lastFcff * (1 + g)) / (wacc - g);
    const pvTerminal = terminalValue / (1 + wacc) ** YEARS;
    const pvExplicit = rows.reduce((sum, row) => sum + row.presentValue, 0);
    const enterpriseValue = pvExplicit + pvTerminal;
    const equityValue = enterpriseValue - netDebt;
    const terminalShare = enterpriseValue > 0 ? pvTerminal / enterpriseValue : null;
    return {
        ke, kdAfterTax, wacc, terminalGrowth: g, rows, terminalValue, pvTerminal, pvExplicit,
        enterpriseValue, netDebt, equityValue, perShare: equityValue / shares, terminalShare,
        terminalHeavy: terminalShare !== null && terminalShare > TERMINAL_SHARE_WARNING,
    };
}
