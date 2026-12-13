import { test } from 'node:test';
import assert from 'node:assert/strict';

import { costOfCapital, privateDcf } from '../../src/portal/static/modules/dcf_calc.js';
import { FIXTURE } from './dcf_fixture.mjs';

// WACC = 4% + 0.5 x 4% = 6%, all equity.
const LOW_WACC = { ...FIXTURE, riskFreePct: 4, beta: 0.5, erpPct: 4, premiumPct: 0, debtWeightPct: 0 };

const close = (actual, expected, tol = 1e-9) => assert.ok(Math.abs(actual - expected) < tol, `${actual} != ${expected}`);

test('cost of capital adds the company premium and taxes the debt', () => {
    const c = costOfCapital(FIXTURE);
    close(c.ke, 0.17);
    close(c.kdAfterTax, 0.075);
    close(c.wacc, 0.151);
});

test('year-one free cash flow follows EBIT(1-t) + D&A - capex - change in working capital', () => {
    const r = privateDcf(FIXTURE);
    const y1 = r.rows[0];
    close(y1.revenue, 110);
    close(y1.ebit, 18.7);
    close(y1.fcff, 11.925);
    assert.equal(r.rows.length, 5);
});

test('enterprise value is explicit plus terminal, equity subtracts net debt', () => {
    const r = privateDcf(FIXTURE);
    close(r.enterpriseValue, r.pvExplicit + r.pvTerminal);
    close(r.equityValue, r.enterpriseValue - 20);
    close(r.perShare, r.equityValue / 10);
    close(r.terminalValue, (r.rows[4].fcff * 1.05) / (0.151 - 0.05));
});

test('terminal growth too close to the discount rate is refused', () => {
    assert.throws(() => privateDcf({ ...LOW_WACC, terminalGrowthPct: 5.8 }), /0.5% below/);
});

test('missing or out-of-range inputs are refused', () => {
    const { beta, ...noBeta } = FIXTURE;
    assert.throws(() => privateDcf(noBeta), /Beta: enter a number/);
    assert.throws(() => privateDcf({ ...FIXTURE, taxPct: 80 }), /Tax rate must be between/);
    assert.throws(() => privateDcf({ ...FIXTURE, shares: 0 }), /shares/);
});

test('a terminal-heavy valuation is flagged', () => {
    const heavy = privateDcf({ ...LOW_WACC, terminalGrowthPct: 5 });
    assert.equal(heavy.terminalHeavy, true);
});
