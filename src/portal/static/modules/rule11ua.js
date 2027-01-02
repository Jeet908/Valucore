/**
 * Rule 57 (Table, Sl. No. 4) of the Income-tax Rules, 2026: fair market value
 * of unquoted equity shares. For valuation dates before 1 April 2026, Rule
 * 11UA(1)(c)(b) of the Income-tax Rules, 1962 sets the same formula.
 *
 *   FMV = (A + B + C + D - L) x (PV) / (PE)
 *
 * A  book value of all assets other than jewellery, artistic work, shares,
 *    securities and immovable property, reduced by (i) income-tax paid less
 *    refund claimed and (ii) amounts shown as assets that do not represent the
 *    value of any asset (e.g. unamortised deferred expenditure).
 * B  open-market value of jewellery and artistic work (registered valuer).
 * C  fair market value of shares and securities (as per this rule).
 * D  stamp duty value of immovable property.
 * L  book value of liabilities, excluding: (i) paid-up equity capital,
 *    (ii) undeclared dividends set apart, (iii) reserves and surplus even if
 *    negative (other than depreciation reserves), (iv) excess tax provision,
 *    (v) provisions for unascertained liabilities, (vi) contingent liabilities
 *    other than arrears of cumulative preference dividend.
 * PV paid-up value of the equity shares being valued.
 * PE total paid-up equity share capital in the balance sheet.
 *
 * Pure functions only: no DOM, so the same code is unit-tested in Node.
 */

/** @typedef {Record<string, number>} Inputs */

export const FIELDS = Object.freeze({
    totalAssets: 'Total assets as per balance sheet',
    excludedAssetsBook: 'Book value of jewellery, artistic work, shares, securities and immovable property',
    taxPaidNet: 'Income-tax paid (advance tax, TDS, TCS) less refund claimed',
    fictitiousAssets: 'Assets that are not real value (unamortised deferred expenditure, preliminary expenses)',
    jewelleryArtFmv: 'B: open-market value of jewellery and artistic work',
    sharesSecuritiesFmv: 'C: fair market value of shares and securities held',
    immovableStampValue: 'D: stamp duty value of immovable property',
    totalLiabilitiesSide: 'Total of the liabilities side of the balance sheet (including capital and reserves)',
    paidUpEquity: 'PE: paid-up equity share capital',
    reservesAndSurplus: 'Reserves and surplus (enter a deficit as negative), excluding depreciation reserves',
    undeclaredDividends: 'Dividends set apart but not yet declared at a general meeting',
    excessTaxProvision: 'Provision for tax in excess of tax payable on book profits',
    unascertainedProvisions: 'Provisions for liabilities that are not ascertained',
    contingentLiabilities: 'Contingent liabilities shown in the balance sheet (other than arrears of cumulative preference dividend)',
    faceValuePerShare: 'PV: paid-up value of one equity share',
    sharesValued: 'Number of shares being transferred (optional)',
});

const NON_NEGATIVE = new Set(Object.keys(FIELDS).filter((key) => key !== 'reservesAndSurplus'));

function num(inputs, key) {
    const value = Number(inputs[key] ?? 0);
    if (!Number.isFinite(value)) throw new Error(`${FIELDS[key]}: enter a number.`);
    if (NON_NEGATIVE.has(key) && value < 0) throw new Error(`${FIELDS[key]}: cannot be negative.`);
    return value;
}

/**
 * @param {Inputs} inputs amounts in one unit (e.g. rupees or lakh); counts in shares
 * @returns {{A:number,B:number,C:number,D:number,L:number,netAssets:number,perShare:number,total:number|null,shareCount:number}}
 */
export function rule11uaValue(inputs) {
    const A = num(inputs, 'totalAssets') - num(inputs, 'excludedAssetsBook')
        - num(inputs, 'taxPaidNet') - num(inputs, 'fictitiousAssets');
    const B = num(inputs, 'jewelleryArtFmv');
    const C = num(inputs, 'sharesSecuritiesFmv');
    const D = num(inputs, 'immovableStampValue');
    const PE = num(inputs, 'paidUpEquity');
    const L = num(inputs, 'totalLiabilitiesSide') - PE - num(inputs, 'reservesAndSurplus')
        - num(inputs, 'undeclaredDividends') - num(inputs, 'excessTaxProvision')
        - num(inputs, 'unascertainedProvisions') - num(inputs, 'contingentLiabilities');
    const PV = num(inputs, 'faceValuePerShare');
    if (PE <= 0) throw new Error('Paid-up equity share capital (PE) must be more than zero.');
    if (PV <= 0) throw new Error('Paid-up value of one share (PV) must be more than zero.');
    if (A < 0) throw new Error('Asset exclusions are larger than total assets. Check the figures.');
    if (L < 0) throw new Error('Liability exclusions are larger than the liabilities side. Check the figures.');
    const netAssets = A + B + C + D - L;
    const perShare = (netAssets * PV) / PE;
    const shareCount = num(inputs, 'sharesValued');
    return {
        A, B, C, D, L, netAssets, perShare, shareCount,
        total: shareCount > 0 ? perShare * shareCount : null,
    };
}
