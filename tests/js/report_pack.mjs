// Opens the download window on a result with the given files and prints what it shows, for the Python check.
import './page_stub.mjs';

window._lastValuationResult = { files: JSON.parse(process.argv[2]) };
const { switchPreviewTab } = await import('../../src/portal/static/modules/valuation.js');

function cardOf(linkId) {
    const card = document.createElement('div');
    document.getElementById(linkId).closest = (selector) => (selector === '.hub-card' ? card : null);
    return card;
}

const [pack, excel] = [cardOf('hub-dl-zip'), cardOf('hub-dl-xlsx')];
const button = document.getElementById('preview-modal-download-btn');
await switchPreviewTab('hub');
const onThePacksTab = !button.hidden;
await switchPreviewTab('dashboard');

process.stdout.write(JSON.stringify({
    'pack card': !pack.hidden,
    'Excel card': !excel.hidden,
    "button on the pack's tab": onThePacksTab,
    'button on another tab': !button.hidden,
}));
