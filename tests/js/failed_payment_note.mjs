// Prints what the account page tells a customer whose last payment failed.
import { failedPaymentNote } from '../../src/portal/static/modules/payment-note.js';

const until = '2027-01-15T12:00:00+00:00';
console.log(JSON.stringify({
    date: new Date(until).toLocaleDateString(),
    stripe: failedPaymentNote('pro', { provider: 'stripe', current_period_end: until }),
    razorpay: failedPaymentNote('pro', { provider: 'razorpay', current_period_end: until }),
    stopped: failedPaymentNote('free', { provider: 'stripe', current_period_end: until }),
}));
