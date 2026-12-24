// Uploads files the way a visitor would and prints what the page asks and sends, for the Python check.
import './page_stub.mjs';

const asks = (question) => ({ message: 'No valuation was run.', question });
const TALLY = asks({ currency: 'INR', currency_named: false, latest_sales: 156000000 });
const DOLLARS = asks({ currency: 'USD', currency_named: true, latest_sales: 5400.25 });
const DAMAGED = { message: 'This file is damaged.' };

const sent = [];
let endings = []; // how the coming runs end; a run without one finds the file damaged
let liveChannel = true;
globalThis.fetch = async (url, options = {}) => {
    const answer = (body) => ({ ok: true, status: 200, text: async () => JSON.stringify(body) });
    if (String(url).endsWith('/model/generate-pack')) {
        sent.push(Object.fromEntries([...options.body.entries()].map(([name, value]) => [name, value.name ?? value])));
        return answer({ job_id: `run-${sent.length}` });
    }
    if (!String(url).includes('/api/v1/jobs/run-')) return answer({});
    const { message, question } = endings.shift() ?? DAMAGED;
    return answer({ status: 'failed', error: message, result: question ? { unit_question: question } : null });
};
globalThis.EventSource = class {
    constructor() { if (!liveChannel) throw new Error('The live channel is blocked.'); }
    addEventListener(type, handler) {
        if (type !== 'error') return;
        const { message, question } = endings.shift() ?? DAMAGED;
        queueMicrotask(() => handler({ data: JSON.stringify({ message, data: { error: message, unit_question: question } }) }));
    }
    close() {}
};
globalThis.setTimeout = (run, wait) => { if (wait <= 2000) setImmediate(run); return 0; }; // short waits pass at once
console.log = console.error = () => {};
globalThis.location = { hash: '', search: '', pathname: '/app', href: 'http://localhost/app' };

const at = (id) => document.getElementById(id);
const form = at('unit-question');
form.hidden = at('dropzone-inline-error').hidden = true;
let focused = '';
for (const id of ['unit-question-title', 'dropzone']) at(id).focus = () => { focused = id; };

const { handleUpload } = await import('../../src/portal/static/modules/valuation.js');
const texts = (node) => (node.children.length ? node.children.flatMap(texts) : [node.textContent]);
const radios = () => at('unit-options').children.flatMap((line) => line.children).filter((node) => node.type === 'radio');

const seen = () => ({
    open: !form.hidden,
    working: at('process-flow').style.display === 'block',
    error: at('dropzone-inline-error').hidden ? '' : at('dropzone-inline-error').textContent,
    focused,
    reason: at('unit-question-reason').textContent,
    currency: { asked: !at('unit-currency-row').hidden, value: at('unit-currency').value },
    options: at('unit-options').children.map((line, i) => [radios()[i].value, ...texts(line).filter(Boolean)]),
    chosen: radios().filter((radio) => radio.checked).map((radio) => radio.value),
});

async function upload(name, ...comingEndings) {
    endings = comingEndings;
    await handleUpload(new File(['accounts'], name));
    return seen();
}

const choose = (unit) => { for (const radio of radios()) radio.checked = radio.value === unit; };
const run = async () => { await form.onsubmit({ preventDefault() {} }); return seen(); };
function useCurrency(code) {
    at('unit-currency').value = code;
    at('unit-currency').onchange();
    return seen();
}

const shown = { 'at first': { open: !form.hidden }, 'another problem': await upload('tally.csv') };
sent.length = 0;

shown.asked = await upload('tally.csv', TALLY);
await run();
shown['no choice'] = { open: !form.hidden, sent: sent.length };
shown['unsupported file'] = await upload('photo.png');
choose('lakhs');
shown['in dollars'] = useCurrency('USD');
useCurrency('INR');
choose('full');
shown['same choice'] = useCurrency('INR').chosen;
shown.answered = await run();

liveChannel = false;
shown['currency named'] = await upload('tally.csv', DOLLARS);
choose('millions');
await run();
shown.sent = [...sent];

liveChannel = true;
shown['asked again'] = await upload('tally.csv', TALLY);
sent.length = 0;
await at('btn-unit-cancel').onclick();
shown.cancelled = { open: !form.hidden, sent: sent.length, focused };

await upload('tally.csv', TALLY);
sent.length = 0;
const other = await upload('other.csv');
shown['another file'] = { open: other.open, sent: sent.map(({ file }) => file) };

process.stdout.write(JSON.stringify(shown));
