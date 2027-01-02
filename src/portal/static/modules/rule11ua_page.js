/**
 * Wires the Rule 57 (formerly Rule 11UA) calculator page. All maths lives in rule11ua.js;
 * nothing is sent to the server.
 */
import { FIELDS, rule11uaValue } from './rule11ua.js';

const format = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2, minimumFractionDigits: 2 });

function readInputs() {
    const inputs = {};
    Object.keys(FIELDS).forEach((key) => {
        const raw = document.getElementById(key)?.value.replace(/,/g, '').trim();
        if (raw) inputs[key] = Number(raw);
    });
    return inputs;
}

function show(id, value) {
    const node = document.getElementById(id);
    if (node) node.textContent = value === null || value === undefined ? '—' : format.format(value);
}

function render() {
    const error = document.getElementById('calc-error');
    const inputs = readInputs();
    if (!inputs.totalAssets && !inputs.totalLiabilitiesSide) {
        error.hidden = true;
        return;
    }
    try {
        const r = rule11uaValue({ faceValuePerShare: 10, ...inputs });
        error.hidden = true;
        ['A', 'B', 'C', 'D', 'L'].forEach((key) => show(`out-${key}`, r[key]));
        show('out-net', r.netAssets);
        show('out-total', r.total);
        show('per-share', r.perShare);
    } catch (problem) {
        error.textContent = problem.message;
        error.hidden = false;
        document.getElementById('per-share').textContent = '—';
    }
}

document.getElementById('calc')?.addEventListener('input', render);
