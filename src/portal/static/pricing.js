// The pricing page: turns the Pro button off while the plan cannot be paid online.
// The Firm and Enterprise buttons lead to a request by email, so they stay on.

import { canPayOnline } from './modules/payment-note.js';

export async function showWhetherProCanBePaid() {
    try {
        const response = await fetch('/api/v1/billing/plans');
        const { plans } = await response.json();
        if (canPayOnline(plans.find((plan) => plan.key === 'pro'), 'INR')) return;
    } catch {
        return; // The button leads to the app, which checks again.
    }
    const button = document.getElementById('choose-pro');
    button.removeAttribute('href');
    button.setAttribute('role', 'link');
    button.setAttribute('aria-disabled', 'true');
    document.getElementById('payment-closed').hidden = false;
}

showWhetherProCanBePaid();
