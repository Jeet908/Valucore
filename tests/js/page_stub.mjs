// A bare stand-in for the browser page: enough for the page scripts to load and write into.
export const elements = new Map();
const listeners = new Map();

function listenOn(target, type, handler) {
    const known = listeners.get(target) ?? {};
    listeners.set(target, { ...known, [type]: [...(known[type] ?? []), handler] });
}

// Does what the page does when this happens to an element, or to something inside it, and waits for it.
export async function trigger(element, type = 'click', target = element) {
    const event = { target, defaultPrevented: false, preventDefault() { this.defaultPrevented = true; } };
    for (const handler of listeners.get(element)?.[type] ?? []) await handler(event);
    return event;
}

function element(id = '') {
    const node = {
        id, textContent: '', innerHTML: '', value: '', style: { setProperty(name, value) { this[name] = value; } }, dataset: {}, hidden: false, children: [],
        classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
        append(...items) { this.children.push(...items); },
        appendChild(item) { this.children.push(item); return item; },
        replaceChildren(...items) { this.children = items; },
        addEventListener(type, handler) { listenOn(this, type, handler); },
        removeEventListener() {}, setAttribute() {}, removeAttribute() {},
        getAttribute: () => null, insertAdjacentElement() {}, remove() {}, scrollIntoView() {}, focus() {},
        querySelector: () => null, querySelectorAll: () => [], closest: () => null,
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
