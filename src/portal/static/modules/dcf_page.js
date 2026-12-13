/**
 * Wires the private-company DCF calculator page. Maths lives in dcf_calc.js;
 * nothing is sent to the server.
 */
import { privateDcf, TERMINAL_SHARE_WARNING } from './dcf_calc.js';

const money = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2, minimumFractionDigits: 2 });
const factor = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 4, minimumFractionDigits: 4 });
const pct = (value) => `${(value * 100).toFixed(2)}%`;

function readInputs() {
    const inputs = {};
    document.querySelectorAll('#calc input').forEach((input) => {
        const raw = input.value.replace(/,/g, '').trim();
        if (raw !== '') inputs[input.id] = Number(raw);
    });
    return inputs;
}

function setText(id, text) {
    const node = document.getElementById(id);
    if (node) node.textContent = text;
}

function renderYears(rows) {
    const body = document.getElementById('year-rows');
    body.replaceChildren();
    rows.forEach((row) => {
        const tr = document.createElement('tr');
        const cells = [
            `Year ${row.year}`, money.format(row.revenue), money.format(row.ebitda), money.format(row.ebit),
            money.format(row.nopat), money.format(row.depreciation), money.format(row.capex),
            money.format(row.workingCapitalChange), money.format(row.fcff), factor.format(row.discountFactor),
            money.format(row.presentValue),
        ];
        cells.forEach((text) => {
            const td = document.createElement('td');
            td.textContent = text;
            tr.appendChild(td);
        });
        body.appendChild(tr);
    });
}

function clearResults() {
    ['out-ke', 'out-wacc', 'out-explicit', 'out-terminal', 'out-ev', 'out-debt', 'out-equity', 'per-share']
        .forEach((id) => setText(id, '—'));
    document.getElementById('year-rows').replaceChildren();
    document.getElementById('terminal-warning').hidden = true;
}

function render() {
    const error = document.getElementById('calc-error');
    try {
        const r = privateDcf(readInputs());
        error.hidden = true;
        setText('out-ke', pct(r.ke));
        setText('out-wacc', pct(r.wacc));
        setText('out-explicit', money.format(r.pvExplicit));
        setText('out-terminal', money.format(r.pvTerminal));
        setText('out-ev', money.format(r.enterpriseValue));
        setText('out-debt', money.format(r.netDebt));
        setText('out-equity', money.format(r.equityValue));
        setText('per-share', money.format(r.perShare));
        renderYears(r.rows);
        const warning = document.getElementById('terminal-warning');
        warning.hidden = !r.terminalHeavy;
        if (r.terminalHeavy) {
            warning.textContent = `${pct(r.terminalShare)} of the value comes after year 5 (above ${pct(TERMINAL_SHARE_WARNING)}). Check the long-run growth and discount rate carefully.`;
        }
    } catch (problem) {
        clearResults();
        error.textContent = problem.message;
        error.hidden = false;
    }
}

document.getElementById('calc')?.addEventListener('input', render);
render();
