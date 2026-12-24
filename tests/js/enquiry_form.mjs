// Uses the pilot and quote form the way a visitor would and prints what they see, for the Python check.
import { elements, trigger } from './page_stub.mjs';

const sent = [];
let answer;
globalThis.fetch = async (url, options = {}) => {
    if (!String(url).endsWith('/enquiries')) return { ok: true, status: 200, text: async () => '{}' };
    sent.push({ url, method: options.method, body: JSON.parse(options.body) });
    if (answer.offline) throw new TypeError('Failed to fetch');
    return { ok: answer.status < 400, status: answer.status, text: async () => JSON.stringify(answer.body) };
};
console.log = console.error = () => {};
globalThis.location = { hash: '', search: '', pathname: '/app', href: 'http://localhost/app' };

const at = (id) => document.getElementById(id);
const popUp = at('enterprise-concierge-modal');
popUp.hidden = at('ent-quote-result').hidden = true;

await import('../../src/portal/static/main.js');
await new Promise(setImmediate);
const { initEnquiryForm } = await import('../../src/portal/static/modules/enquiry.js');
const { renderPlans } = await import('../../src/portal/static/modules/billing.js');

window.marketLensPlans = [{ key: 'enterprise', name: 'Enterprise', prices: {}, features: [] }];
renderPlans();
const everything = (node) => [node, ...node.children.flatMap(everything)];
const planButton = everything(elements.get('plan-grid')).find((node) => node.textContent === 'Talk to us');
const buttons = {
    'Book a pilot (main screen)': at('btn-guest-trial'),
    'Book a pilot (menu)': at('drawer-trial-btn'),
    'Talk to us (plans)': planButton,
};

const seen = () => ({
    open: !popUp.hidden,
    kind: popUp.dataset.kind,
    words: ['concierge-badge-text', 'concierge-price-pill', 'concierge-title', 'concierge-desc']
        .map((id) => at(id).textContent),
    form: !at('ent-quote-form').hidden,
    button: at('btn-ent-quote-submit').textContent,
    canSend: !at('btn-ent-quote-submit').disabled,
    message: at('ent-quote-result').hidden ? '' : at('ent-quote-result').textContent,
});
const opened = () => (popUp.hidden ? null : popUp.dataset.kind);
const close = () => trigger(at('ent-concierge-close'));

function fillIn() {
    at('ent-company-name').value = ' Apex Advisory ';
    at('ent-contact-email').value = ' partner@apex.example ';
    at('ent-seats-count').value = '6 to 10';
    at('ent-erp-system').value = 'Tally';
}

async function send(reply) {
    answer = reply;
    const sending = trigger(at('ent-quote-form'), 'submit');
    const during = seen();
    const { defaultPrevented } = await sending;
    return { during, after: seen(), staysOnThePage: defaultPrevented };
}

const shown = { atFirst: opened(), buttons: {}, links: {} };
for (const [name, button] of Object.entries(buttons)) {
    await trigger(button);
    shown.buttons[name] = opened();
    await close();
}

for (const [kind, button] of [['pilot', at('drawer-trial-btn')], ['quote', planButton]]) {
    await trigger(button);
    shown[kind] = { opened: seen() };
    fillIn();
    shown[kind].sent = await send({ status: 201, body: { status: 'received' } });
    await close();
    shown[kind].closed = opened();
}

await trigger(at('drawer-trial-btn'));
shown.again = seen();
fillIn();
shown.refused = (await send({ status: 429, body: { detail: 'Too many requests from your network.' } })).after;
shown.broken = (await send({ status: 500, body: { detail: 'Internal server error.' } })).after;
shown.offline = (await send({ offline: true })).after;
shown.stillTyped = at('ent-company-name').value;
await trigger(popUp, 'click', at('ent-company-name'));
shown.clickedInside = opened();
await trigger(popUp);
shown.clickedOutside = opened();

for (const hash of ['#quote', '#pricing', '']) {
    popUp.hidden = true;
    location.hash = hash;
    initEnquiryForm();
    shown.links[hash] = opened();
}

process.stdout.write(JSON.stringify({ sent, shown }));
