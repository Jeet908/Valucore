// A bare stand-in for the browser page: enough for the page scripts to load and write into.
export const elements = new Map();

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
globalThis.requestAnimationFrame = () => 0;
globalThis.setTimeout = () => 0;
globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };
