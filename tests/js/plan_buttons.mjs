// Draws the plan cards and the pricing page with payment open and closed, and prints what a visitor sees.
import { elements } from './page_stub.mjs';

let answer;
globalThis.fetch = async (url) => {
    const body = answer(String(url));
    return { ok: true, status: 200, json: async () => body, text: async () => JSON.stringify(body) };
};
globalThis.location = { hash: '', search: '', pathname: '/app', href: 'http://localhost/app' };
console.log = console.error = () => {};

const { renderPlans } = await import('../../src/portal/static/modules/billing.js');
const { refreshFeatures } = await import('../../src/portal/static/modules/auth.js');
const { appState } = await import('../../src/portal/static/modules/api.js');

const NAMES = { pro: 'Pro', business: 'Firm', enterprise: 'Enterprise' };
const plansPaidIn = (currencies) => Object.entries(NAMES).map(([key, name]) => (
    { key, name, prices: {}, features: [], monthly_valuations: 1, checkout_currencies: currencies }));
const everything = (node) => [node, ...node.children.flatMap(everything)];

function seen(card) {
    const parts = everything(card);
    const button = parts.find((node) => /-button/.test(node.className ?? ''));
    return {
        button: button.textContent,
        on: !button.disabled,
        cardLink: parts.some((node) => node.className === 'plan-secondary-link'),
        note: parts.find((node) => node.className === 'locked-note')?.textContent ?? '',
    };
}

function draw(currencies, currentAccount = null) {
    appState.setState({ plans: plansPaidIn(currencies), currentAccount });
    renderPlans();
    const cards = elements.get('plan-grid').children.map((card) => [card.dataset.planKey, seen(card)]);
    return { cards: Object.fromEntries(cards), saysHowToPay: !document.getElementById('payment-methods').hidden };
}

const app = {
    closed: draw([]),
    onlyDollars: draw(['USD']),
    unknown: draw(undefined),
    open: draw(['INR']),
    ownPlan: draw([], { plan: { key: 'pro' }, user: { email: 'partner@apex.example' } }),
};

answer = () => ({ features: { email_verification: false, google_sign_in: true, razorpay: false } });
await refreshFeatures();
const noteFromSettings = document.getElementById('billing-note').textContent;

const { showWhetherProCanBePaid } = await import('../../src/portal/static/pricing.js');

async function pricingPage(reply) {
    const button = document.getElementById('choose-pro');
    const note = document.getElementById('payment-closed');
    const removed = [];
    const set = {};
    note.hidden = true;
    button.removeAttribute = (name) => removed.push(name);
    button.setAttribute = (name, value) => { set[name] = value; };
    answer = reply;
    await showWhetherProCanBePaid();
    return { note: !note.hidden, removed, set };
}

const pricing = {
    closed: await pricingPage(() => ({ plans: plansPaidIn([]) })),
    open: await pricingPage(() => ({ plans: plansPaidIn(['INR']) })),
    offline: await pricingPage(() => { throw new TypeError('Failed to fetch'); }),
};

process.stdout.write(JSON.stringify({ app, noteFromSettings, pricing }));
