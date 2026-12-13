/**
 * src/portal/static/modules/firm.js
 * Firm team (members, invites) and client folders. DOM is built with
 * textContent only; nothing from the server is parsed as HTML.
 */

import { apiRequest, appState, showToast } from './api.js';

const INVITE_PARAM = 'firm_invite';
const PENDING_INVITE_KEY = 'valucore_pending_firm_invite';

let folders = [];

function el(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
}

function button(text, onClick, className = 'secondary-button') {
    const node = el('button', text, className);
    node.type = 'button';
    node.addEventListener('click', onClick);
    return node;
}

async function run(action, success) {
    try {
        const result = await action();
        if (success) showToast(success, 'success');
        return result;
    } catch (error) {
        showToast(error.message || 'Something went wrong.', 'error');
        return null;
    }
}

/** The folder chosen in the history filter, or '' for all valuations. */
export function selectedHistoryFolder() {
    return document.getElementById('history-folder-filter')?.value || '';
}

/** The folder chosen for the next upload, or '' for none. */
export function selectedUploadFolder() {
    return document.getElementById('upload-folder')?.value || '';
}

function fillFolderSelect(select, emptyLabel) {
    if (!select) return;
    const current = select.value;
    select.replaceChildren(el('option', emptyLabel));
    select.firstChild.value = '';
    folders.forEach((folder) => {
        const option = el('option', `${folder.name} (${folder.valuations})`);
        option.value = folder.id;
        select.appendChild(option);
    });
    select.value = folders.some((f) => f.id === current) ? current : '';
}

/** A per-valuation dropdown that files the valuation into a client folder. */
export function folderPicker(jobId, folderId) {
    const select = el('select', undefined, 'job-folder-select');
    select.setAttribute('aria-label', 'Client folder for this valuation');
    fillFolderSelect(select, 'No folder');
    select.value = folderId || '';
    select.addEventListener('change', async () => {
        const saved = await run(() => apiRequest(`/api/v1/jobs/${encodeURIComponent(jobId)}/folder`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ folder_id: select.value || null }),
        }), 'Valuation filed.');
        if (saved) await loadFolders();
    });
    return select;
}

async function loadFolders() {
    const data = await apiRequest('/api/v1/folders');
    folders = data.folders || [];
    fillFolderSelect(document.getElementById('history-folder-filter'), 'All valuations');
    fillFolderSelect(document.getElementById('upload-folder'), 'No client folder');
    const uploadRow = document.getElementById('upload-folder-row');
    if (uploadRow) uploadRow.style.display = 'block';
    const deleteBtn = document.getElementById('btn-delete-folder');
    if (deleteBtn) deleteBtn.hidden = !selectedHistoryFolder();
}

async function createFolder() {
    const input = document.getElementById('new-folder-name');
    const name = input?.value.trim();
    if (!name) {
        showToast('Type a client name first.', 'error');
        return;
    }
    const created = await run(() => apiRequest('/api/v1/folders', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name }),
    }), `Folder "${name}" created.`);
    if (created) {
        input.value = '';
        await loadFolders();
    }
}

async function deleteFolder() {
    const folderId = selectedHistoryFolder();
    const folder = folders.find((f) => f.id === folderId);
    if (!folder) return;
    if (!window.confirm(`Delete the folder "${folder.name}"? Its valuations are kept and become unfiled.`)) return;
    const done = await run(() => apiRequest(`/api/v1/folders/${encodeURIComponent(folderId)}`, { method: 'DELETE' }), 'Folder deleted.');
    if (done) {
        document.getElementById('history-folder-filter').value = '';
        await loadFolders();
        window._refreshJobHistory?.();
    }
}

function renderMembers(firm) {
    const list = document.getElementById('firm-members');
    if (!list) return;
    list.replaceChildren();
    const isOwner = firm.role === 'owner';
    firm.members.forEach((member) => {
        const row = el('div', undefined, 'job-row');
        row.appendChild(el('span', `${member.email} · ${member.role}`));
        if (isOwner && member.role !== 'owner') {
            row.appendChild(button('Remove', async () => {
                if (!window.confirm(`Remove ${member.email} from the firm? They lose access to the firm's valuations.`)) return;
                const done = await run(() => apiRequest(`/api/v1/firm/members/${encodeURIComponent(member.user_id)}`, { method: 'DELETE' }), 'Member removed.');
                if (done) await loadFirm();
            }));
        }
        list.appendChild(row);
    });
    firm.invites.forEach((invite) => {
        const row = el('div', undefined, 'job-row');
        row.appendChild(el('span', `${invite.email} · invited`));
        row.appendChild(button('Cancel', async () => {
            const done = await run(() => apiRequest(`/api/v1/firm/invites/${encodeURIComponent(invite.id)}`, { method: 'DELETE' }), 'Invitation cancelled.');
            if (done) await loadFirm();
        }));
        list.appendChild(row);
    });
}

async function sendInvite() {
    const input = document.getElementById('invite-email');
    const email = input?.value.trim();
    if (!email) return;
    const invite = await run(() => apiRequest('/api/v1/firm/invites', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email }),
    }));
    if (!invite) return;
    input.value = '';
    const linkBox = document.getElementById('invite-link');
    if (linkBox) {
        linkBox.hidden = false;
        linkBox.textContent = invite.emailed
            ? `Invitation emailed to ${invite.email}. You can also send them this link: ${invite.invite_link}`
            : `Send ${invite.email} this link (valid for 7 days): ${invite.invite_link}`;
    }
    await loadFirm();
}

async function loadFirm() {
    const firm = await apiRequest('/api/v1/firm');
    const section = document.getElementById('firm-panel');
    if (!section) return;
    section.hidden = false;
    const isOwner = firm.role === 'owner';
    const seats = document.getElementById('firm-seats');
    if (seats) {
        seats.textContent = firm.team_enabled
            ? `${firm.seats.used} of ${firm.seats.limit} seats used`
            : 'Team accounts come with the Firm plan.';
    }
    const inviteRow = document.getElementById('firm-invite-row');
    if (inviteRow) inviteRow.style.display = isOwner && firm.team_enabled ? 'flex' : 'none';
    const leaveBtn = document.getElementById('btn-leave-firm');
    if (leaveBtn) leaveBtn.hidden = firm.role !== 'member';
    renderMembers(firm);
}

async function leaveFirm() {
    if (!window.confirm('Leave this firm? You will lose access to its valuations and folders.')) return;
    const done = await run(() => apiRequest('/api/v1/firm/leave', { method: 'POST' }), 'You have left the firm.');
    if (done) await refreshFirm();
}

async function acceptPendingInvite() {
    const token = sessionStorage.getItem(PENDING_INVITE_KEY);
    if (!token) return;
    sessionStorage.removeItem(PENDING_INVITE_KEY);
    await run(() => apiRequest('/api/v1/firm/invites/accept', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ token }),
    }), 'You have joined the firm.');
}

/** Reload firm and folders for the signed-in user. Safe to call often. */
export async function refreshFirm() {
    if (!appState.getState().currentAccount) return;
    await acceptPendingInvite();
    try {
        await Promise.all([loadFolders(), loadFirm()]);
    } catch {
        // Folders and team are optional; the rest of the account still works.
    }
}

export function initFirm() {
    const params = new URLSearchParams(window.location.search);
    const token = params.get(INVITE_PARAM);
    if (token) {
        sessionStorage.setItem(PENDING_INVITE_KEY, token);
        params.delete(INVITE_PARAM);
        const query = params.toString();
        window.history.replaceState({}, '', `${window.location.pathname}${query ? `?${query}` : ''}${window.location.hash}`);
        if (!appState.getState().currentAccount) {
            showToast('Sign in with the invited email to join the firm.', 'info');
        }
    }
    document.getElementById('btn-create-folder')?.addEventListener('click', createFolder);
    document.getElementById('btn-delete-folder')?.addEventListener('click', deleteFolder);
    document.getElementById('btn-send-invite')?.addEventListener('click', sendInvite);
    document.getElementById('btn-leave-firm')?.addEventListener('click', leaveFirm);
    document.getElementById('history-folder-filter')?.addEventListener('change', () => {
        const deleteBtn = document.getElementById('btn-delete-folder');
        if (deleteBtn) deleteBtn.hidden = !selectedHistoryFolder();
        window._refreshJobHistory?.();
    });
}
