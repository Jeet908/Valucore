// Opens the checks window on saved answers from the server and prints what it shows, for the Python check.
import './page_stub.mjs';

const [record, lookup, review] = process.argv.slice(2);
globalThis.fetch = async (url) => ({
    ok: true, status: 200, text: async () => (String(url).endsWith('/verify-hash') ? lookup : record),
});

const { openAuditLedgerModal, renderQuantReview, verifyAuditHash } = await import('../../src/portal/static/modules/valuation.js');
await openAuditLedgerModal('job-1');
await verifyAuditHash('ab'.repeat(32));
renderQuantReview({ quant_review: JSON.parse(review) });

function shown(id) {
    const node = document.getElementById(id);
    return [node, ...node.children].map((part) => `${part.textContent} ${part.innerHTML}`).join(' ');
}

process.stdout.write(JSON.stringify({
    checks: shown('audit-modal-checks'),
    lookup: shown('audit-verify-hash-status'),
    review: `${shown('quant-review-summary')} ${shown('quant-review-items')}`,
}));
