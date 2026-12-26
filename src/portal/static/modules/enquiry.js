/**
 * src/portal/static/modules/enquiry.js
 * The pilot and quote form. It passes a firm's request to the site's owner; it switches nothing on.
 */

import { apiRequest } from './api.js';

const WORDS = Object.freeze({
    pilot: Object.freeze({
        badge: '14-day pilot',
        terms: 'No commitment',
        title: 'Book a pilot for your firm',
        intro: 'Try Parvouch on your own engagements for 14 days. Tell us about your firm and we will reply by email to set it up.',
        next: 'to set up your pilot',
    }),
    quote: Object.freeze({
        badge: 'Enterprise',
        terms: 'Payment by invoice',
        title: 'Ask for a quote',
        intro: 'For larger firms that need single sign-on and reports under their own brand. Tell us about your firm and we will reply by email with a quote.',
        next: 'with a quote',
    }),
});

const byId = (id) => document.getElementById(id);
const typed = (id) => byId(id).value.trim();

function say(message) {
    const result = byId('ent-quote-result');
    result.textContent = message;
    result.hidden = !message;
}

function allowSending(allowed) {
    const button = byId('btn-ent-quote-submit');
    button.disabled = !allowed;
    button.textContent = allowed ? 'Send request' : 'Sending…';
}

/** Open the form for a "pilot" or a "quote". */
export function openEnquiryForm(kind) {
    const popUp = byId('enterprise-concierge-modal');
    const words = WORDS[kind];
    popUp.dataset.kind = kind;
    byId('concierge-badge-text').textContent = words.badge;
    byId('concierge-price-pill').textContent = words.terms;
    byId('concierge-title').textContent = words.title;
    byId('concierge-desc').textContent = words.intro;
    byId('ent-quote-form').hidden = false;
    say('');
    popUp.hidden = false;
}

function closeEnquiryForm() {
    byId('enterprise-concierge-modal').hidden = true;
}

async function sendEnquiry(event) {
    event.preventDefault();
    const { kind } = byId('enterprise-concierge-modal').dataset;
    const contact_email = typed('ent-contact-email');
    say('');
    allowSending(false);
    try {
        await apiRequest('/api/v1/enquiries', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                kind,
                company_name: typed('ent-company-name'),
                contact_email,
                team_size: typed('ent-seats-count'),
                accounting_system: typed('ent-erp-system'),
            }),
        });
        byId('ent-quote-form').hidden = true;
        say(`We have your request. We will write to ${contact_email} ${WORDS[kind].next}.`);
    } catch (error) {
        const refused = error.status >= 400 && error.status < 500;
        say(refused ? error.message : 'Your request did not go through. Please try again in a minute.');
    } finally {
        allowSending(true);
    }
}

export function initEnquiryForm() {
    const popUp = byId('enterprise-concierge-modal');
    byId('ent-concierge-close').addEventListener('click', closeEnquiryForm);
    popUp.addEventListener('click', (event) => {
        if (event.target === popUp) closeEnquiryForm();
    });
    byId('ent-quote-form').addEventListener('submit', sendEnquiry);
    // "Talk to us" on the pricing page links to /app#quote.
    if (window.location.hash === '#quote') openEnquiryForm('quote');
}
