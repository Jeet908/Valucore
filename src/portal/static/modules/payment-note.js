/**
 * src/portal/static/modules/payment-note.js
 * What a customer reads about paying: whether a plan can be bought online, and how to fix a failed payment.
 */

export const PAYMENT_CLOSED = 'Online payment is not open yet.';

/** The server lists the currencies whose payment service is set up. */
export function canPayOnline(plan, currency) {
    return Boolean(plan?.checkout_currencies?.includes(currency));
}

export function failedPaymentNote(planKey, subscription) {
    const fix = subscription.provider === 'razorpay'
        ? 'use the link in the email from Razorpay'
        : 'choose Manage Billing';
    if (planKey === 'free') {
        return `Your last payment failed, so your plan has stopped. To restart it, ${fix}.`;
    }
    const end = new Date(subscription.current_period_end).toLocaleDateString();
    return `Your last payment failed. Your plan stays active until ${end}. To keep it, ${fix}.`;
}
