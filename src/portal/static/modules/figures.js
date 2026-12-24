/**
 * src/portal/static/modules/figures.js
 * How the results page writes prices and amounts.
 */

const LONG_AMOUNT = 1e6; // from here on decimals say nothing, and make a figure too long for its place

/** A price with its thousands marked, such as "₹2,452.87". */
export function priceText(symbol, price, decimals = 2) {
    const shown = Math.abs(price) < LONG_AMOUNT ? decimals : 0;
    return `${symbol}${price.toLocaleString(undefined, { minimumFractionDigits: shown, maximumFractionDigits: shown })}`;
}

/** An amount with its unit, such as "₹45,210 Cr". */
export function amountText(symbol, amount, unit) {
    const text = (Math.abs(amount) < LONG_AMOUNT ? amount : Math.round(amount)).toLocaleString();
    return `${symbol}${text} ${unit}`.trim();
}

/** Writes a headline figure, and how long it is, so that the stylesheet can size it to its card. */
export function showHeadline(element, text) {
    if (!element) return;
    element.textContent = text;
    element.style.setProperty('--chars', text.length);
}
