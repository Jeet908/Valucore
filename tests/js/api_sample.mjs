// Copies the Python API sample the way a visitor would and prints it, for the Python check.
import './page_stub.mjs';

globalThis.fetch = async () => ({ ok: true, status: 200, text: async () => '{}' });
globalThis.location = { hash: '', search: '', pathname: '/app', href: 'https://app.example/app', origin: 'https://app.example' };
let copied = '';
Object.defineProperty(globalThis, 'navigator', { value: { clipboard: { writeText: async (text) => { copied = text; } } } });

const { copyApiSnippet } = await import('../../src/portal/static/modules/billing.js');
copyApiSnippet('python');
await new Promise(setImmediate);
process.stdout.write(copied);
