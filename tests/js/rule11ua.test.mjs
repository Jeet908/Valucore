import { test } from 'node:test';
import assert from 'node:assert/strict';

import { rule11uaValue } from '../../src/portal/static/modules/rule11ua.js';

const BASE = {
    totalAssets: 1000,
    excludedAssetsBook: 150, // 100 immovable property + 50 shares at book value
    taxPaidNet: 20,
    fictitiousAssets: 10,
    sharesSecuritiesFmv: 80,
    immovableStampValue: 300,
    totalLiabilitiesSide: 1000,
    paidUpEquity: 100,
    reservesAndSurplus: 400,
    unascertainedProvisions: 15,
    faceValuePerShare: 10,
    sharesValued: 1000,
};

test('worked example follows (A + B + C + D - L) x PV / PE', () => {
    const r = rule11uaValue(BASE);
    assert.equal(r.A, 820);
    assert.equal(r.L, 485);
    assert.equal(r.netAssets, 715);
    assert.equal(r.perShare, 71.5);
    assert.equal(r.total, 71500);
});

test('a negative reserve is still excluded, which raises L', () => {
    const r = rule11uaValue({ ...BASE, reservesAndSurplus: -50 });
    assert.equal(r.L, 935);
    assert.equal(r.perShare, 26.5);
});

test('blank optional fields count as zero and no share count gives no total', () => {
    const r = rule11uaValue({ totalAssets: 500, totalLiabilitiesSide: 500, paidUpEquity: 50, reservesAndSurplus: 150, faceValuePerShare: 10 });
    assert.equal(r.L, 300);
    assert.equal(r.perShare, 40);
    assert.equal(r.total, null);
});

test('invalid inputs are rejected with a clear message', () => {
    assert.throws(() => rule11uaValue({ ...BASE, paidUpEquity: 0 }), /PE/);
    assert.throws(() => rule11uaValue({ ...BASE, faceValuePerShare: 0 }), /PV/);
    assert.throws(() => rule11uaValue({ ...BASE, taxPaidNet: -1 }), /cannot be negative/);
    assert.throws(() => rule11uaValue({ ...BASE, excludedAssetsBook: 2000 }), /Asset exclusions/);
    assert.throws(() => rule11uaValue({ ...BASE, totalAssets: 'abc' }), /enter a number/);
});
