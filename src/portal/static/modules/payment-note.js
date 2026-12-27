/**
 * src/portal/static/modules/payment-note.js
 * What a customer reads after a failed payment: how long the plan stays, and where to fix it.
 */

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
