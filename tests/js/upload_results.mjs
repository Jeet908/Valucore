// Fills the results page from a saved upload result and prints what it shows, for the Python check.
import { readFileSync } from 'node:fs';
import { elements } from './page_stub.mjs';

const { renderUploadDashboard } = await import('../../src/portal/static/modules/valuation.js');
renderUploadDashboard(JSON.parse(readFileSync(process.argv[2], 'utf8')));

const shown = Object.fromEntries([...elements].map(([id, node]) => [id, node.textContent]));
shown.notes = document.getElementById('model-notes-list').children.map((item) => item.textContent);
process.stdout.write(JSON.stringify(shown));
