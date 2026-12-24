// Fills the results page from a saved result and prints how it writes long figures, for the Python check.
import { readFileSync } from 'node:fs';
import { elements } from './page_stub.mjs';

const { drawBadge, initMonteCarloCanvas } = await import('../../src/portal/static/modules/charts.js');
const { priceText } = await import('../../src/portal/static/modules/figures.js');
const { renderUploadDashboard } = await import('../../src/portal/static/modules/valuation.js');

const result = JSON.parse(readFileSync(process.argv[2], 'utf8'));
renderUploadDashboard(result);
const headline = Object.fromEntries(['val-fair-price', 'val-ev', 'val-equity'].map((id) => {
    const { textContent, style } = elements.get(id);
    return [id, [textContent, style['--chars']]];
}));

// Draws a label on a chart 600 wide with letters 6 wide, and notes where its box and its text go.
function label(text, x) {
    const across = [];
    let written = null;
    const note = (at) => { across.push(at); };
    const ctx = {
        measureText: (words) => ({ width: 6 * words.length }), beginPath() {}, closePath() {}, fill() {}, stroke() {},
        moveTo: note, lineTo: note, quadraticCurveTo: (turn, y, at) => { note(at); },
        fillText: (words, at) => { written = [words, at]; },
    };
    drawBadge(ctx, text, x, 10, 600, { fill: '#fff', ink: '#000' });
    return { box: [Math.min(...across), Math.max(...across)], text: written };
}

// Everything written on the bell curve of a company with this market price, and where its middle goes.
function bellCurve(marketPrice, width = 600) {
    const written = [];
    const own = {
        fillText: (words, at) => { written.push([words, at]); }, measureText: (words) => ({ width: 6 * words.length }),
        createLinearGradient: () => ({ addColorStop() {} }),
    };
    const canvas = { getContext: () => new Proxy(own, { get: (known, name) => known[name] ?? (() => {}) }) };
    const find = document.getElementById;
    document.getElementById = (id) => (id === 'mc-bell-canvas' ? canvas : find(id));
    document.getElementById('mc-canvas-container').getBoundingClientRect = () => ({ width, height: 300 });
    initMonteCarloCanvas({ ...result, company: { ...result.company, current_market_price: marketPrice } });
    document.getElementById = find;
    return written;
}

process.stdout.write(JSON.stringify({
    'without a market price': bellCurve(result.company.current_market_price),
    'with a market price': bellCurve(1e10),
    'on a phone': bellCurve(result.company.current_market_price, 281),
    headline,
    prices: [priceText('\u20b9', 40820681.12), priceText('\u20b9', 2452.87), priceText('$', 999999.99), priceText('$', 1234567.89),
        priceText('\u20b9', 50.12, 1), priceText('$', -12.5)],
    labels: [label('Median: \u20b940,940,287', 300), label('VaR 95%: \u20b932,115,719', 4), label('Market: \u20b91.0', 598)],
}));
