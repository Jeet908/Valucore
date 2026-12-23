// Fills the results page from a saved upload result and prints what it shows, for the Python check.
import { readFileSync } from 'node:fs';

const elements = new Map();

function element(id = '') {
    const node = {
        id, textContent: '', innerHTML: '', value: '', style: {}, dataset: {}, hidden: false, children: [],
        classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
        append(...items) { this.children.push(...items); },
        appendChild(item) { this.children.push(item); return item; },
        replaceChildren(...items) { this.children = items; },
        addEventListener() {}, removeEventListener() {}, setAttribute() {}, removeAttribute() {},
        getAttribute: () => null, insertAdjacentElement() {}, remove() {}, scrollIntoView() {},
        querySelector: () => null, querySelectorAll: () => [],
        getBoundingClientRect: () => ({ width: 0, height: 0 }),
    };
    node.parentElement = { querySelector: () => null };
    return node;
}

globalThis.document = {
    getElementById(id) {
        if (id.endsWith('-canvas') || id === 'market-check-panel') return null;
        if (!elements.has(id)) elements.set(id, element(id));
        return elements.get(id);
    },
    createElement: () => element(),
    querySelector: () => null,
    querySelectorAll: () => [],
    addEventListener() {},
    documentElement: element(),
    body: element(),
    cookie: '',
};
globalThis.window = globalThis;
globalThis.addEventListener = () => {};
globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };

const { renderUploadDashboard } = await import('../../src/portal/static/modules/valuation.js');
renderUploadDashboard(JSON.parse(readFileSync(process.argv[2], 'utf8')));

const shown = Object.fromEntries([...elements].map(([id, node]) => [id, node.textContent]));
shown.notes = document.getElementById('model-notes-list').children.map((item) => item.textContent);
process.stdout.write(JSON.stringify(shown));
