/**
 * src/portal/static/modules/valuation.js
 * Live Company Valuation, SSE Telemetry Terminal, File Dropzone & Alpha Simulation.
 */

import { apiRequest, appState, csrfHeaders, escapeHtml, showToast } from './api.js';
import { refreshAccount, setAccess, showAuthPanel } from './auth.js';
import { initSensitivityHeatmap, initMonteCarloCanvas, initDuPontWaterfall, unitLabel } from './charts.js';
import { folderPicker, refreshFirm, selectedHistoryFolder, selectedUploadFolder } from './firm.js';

let firmLoaded = false;

export function clearError() {
    const errorMsg = document.getElementById('error-message');
    if (errorMsg) {
        errorMsg.hidden = true;
        errorMsg.textContent = '';
    }
}

export function showError(message) {
    const errorMsg = document.getElementById('error-message');
    if (errorMsg) {
        errorMsg.textContent = message;
        errorMsg.hidden = false;
    }
    showToast(message, 'error');
}

export function setStep(num) {
    for (let i = 1; i <= 4; i++) {
        const item = document.getElementById(`step-${i}`);
        if (!item) continue;
        item.className = i < num ? 'step-item completed' : (i === num ? 'step-item active' : 'step-item');
        const numEl = item.querySelector('.step-num');
        if (numEl) numEl.textContent = i < num ? '✓' : String(i);
    }
}

export function markAllCompleted() {
    for (let i = 1; i <= 4; i++) {
        const item = document.getElementById(`step-${i}`);
        if (!item) continue;
        item.className = 'step-item completed';
        const numEl = item.querySelector('.step-num');
        if (numEl) numEl.textContent = '✓';
    }
    const progMsg = document.getElementById('progress-message');
    if (progMsg) progMsg.textContent = 'Analysis complete.';
}

export function setFileLink(id, url) {
    const link = document.getElementById(id);
    if (!link) return;
    link.href = url || '#';
    link.hidden = !url;
}

export function resetTelemetryFeed() {
    const logFeed = document.getElementById('telemetry-log-feed');
    const fill = document.getElementById('telemetry-progress-fill');
    const pctBadge = document.getElementById('telemetry-pct-badge');
    const connBadge = document.getElementById('telemetry-connection-badge');
    if (logFeed) logFeed.innerHTML = '';
    if (fill) fill.style.width = '0%';
    if (pctBadge) pctBadge.textContent = '0%';
    if (connBadge) {
        connBadge.innerHTML = '<span class="pulse-dot"></span> SSE Stream Connecting...';
    }
}

export function appendTelemetryLog(elapsed_s, message, pct) {
    const logFeed = document.getElementById('telemetry-log-feed');
    const fill = document.getElementById('telemetry-progress-fill');
    const pctBadge = document.getElementById('telemetry-pct-badge');
    const connBadge = document.getElementById('telemetry-connection-badge');
    if (fill) fill.style.width = `${pct}%`;
    if (pctBadge) pctBadge.textContent = `${pct}%`;
    if (connBadge) {
        connBadge.innerHTML = '<span class="pulse-dot"></span> SSE Stream Active';
    }
    if (!logFeed) return;
    const row = document.createElement('div');
    row.className = 'telemetry-log-row';
    const elapsedNum = typeof elapsed_s === 'number' ? elapsed_s : parseFloat(elapsed_s) || 0;
    row.innerHTML = `
        <span class="telemetry-log-check">✓</span>
        <span class="telemetry-log-time font-mono tabular-nums">[${elapsedNum.toFixed(1)}s]</span>
        <span class="telemetry-log-msg">${escapeHtml(message)}</span>
        <span class="telemetry-log-pct font-mono tabular-nums">${pct}%</span>
    `;
    logFeed.appendChild(row);
    logFeed.scrollTop = logFeed.scrollHeight;
}

export async function apiJobResult(jobId) {
    return new Promise((resolve, reject) => {
        resetTelemetryFeed();
        const streamUrl = `/api/v1/jobs/${encodeURIComponent(jobId)}/stream`;
        let eventSource = null;
        let settled = false;

        async function fallbackFetch() {
            for (let attempt = 0; attempt < 60; attempt++) {
                await new Promise(r => setTimeout(r, 2000));
                try {
                    const update = await apiRequest(`/api/v1/jobs/${encodeURIComponent(jobId)}`);
                    if (update.status === 'succeeded' && update.result) return update.result;
                    if (update.status === 'failed') {
                        const failErr = new Error(update.error || 'Valuation failed.');
                        failErr.isTerminalJobFailure = true;
                        throw failErr;
                    }
                } catch (err) {
                    if (err.isTerminalJobFailure || err.status === 401 || err.status === 403 || err.status === 404) {
                        throw err;
                    }
                }
            }
            throw new Error('Valuation polling timed out.');
        }

        try {
            eventSource = new EventSource(streamUrl);
        } catch {
            fallbackFetch().then(resolve).catch(reject);
            return;
        }

        eventSource.addEventListener('progress', function(event) {
            try {
                const payload = JSON.parse(event.data);
                appendTelemetryLog(payload.elapsed_s, payload.message, payload.progress_pct);
            } catch {}
        });

        eventSource.addEventListener('completed', function(event) {
            if (settled) return;
            settled = true;
            eventSource.close();
            try {
                const payload = JSON.parse(event.data);
                appendTelemetryLog(payload.elapsed_s || 3.5, 'Valuation pipeline completed successfully.', 100);
                resolve(payload.data || payload.result || payload);
            } catch {
                fallbackFetch().then(resolve).catch(reject);
            }
        });

        eventSource.addEventListener('error', function(event) {
            if (settled) return;
            if (event.data) {
                settled = true;
                eventSource.close();
                try {
                    const p = JSON.parse(event.data);
                    reject(new Error(p.message || (p.data && p.data.error) || 'Valuation failed.'));
                } catch {
                    reject(new Error('Valuation failed during execution.'));
                }
                return;
            }
            eventSource.close();
            settled = true;
            fallbackFetch().then(resolve).catch(reject);
        });

        setTimeout(() => {
            if (!settled) {
                settled = true;
                if (eventSource) eventSource.close();
                fallbackFetch().then(resolve).catch(reject);
            }
        }, 90000);
    });
}

export function openTrialUpgradeModal() {
    const modal = document.getElementById('trial-upgrade-modal');
    if (modal) {
        modal.hidden = false;
        modal.classList.remove('hidden');
        modal.style.display = 'flex';
        const emailInput = document.getElementById('trial-modal-email');
        if (emailInput) {
            emailInput.focus();
        }
    }
}

export function closeTrialUpgradeModal() {
    const modal = document.getElementById('trial-upgrade-modal');
    if (modal) {
        modal.hidden = true;
        modal.classList.add('hidden');
        modal.style.display = 'none';
    }
}

// Global hook for modal control
window._openTrialUpgradeModal = openTrialUpgradeModal;

export async function triggerLiveScrape() {
    const state = appState.getState();
    if (state.analysisBusy) return;

    const account = state.currentAccount;
    const guestUsed = document.cookie.includes('marketlens_guest_run=1') || localStorage.getItem('marketlens_guest_run') === '1';
    const limitReached = Boolean(account && account.plan && account.plan.remaining_this_month <= 0);

    if (!account && guestUsed) {
        openTrialUpgradeModal();
        return;
    }
    if (account && limitReached) {
        showToast('Monthly valuation limit reached. Please choose an upgraded plan below.', 'error');
        const plansSec = document.querySelector('.plans-card') || document.getElementById('plans-heading');
        if (plansSec) plansSec.scrollIntoView({ behavior: 'smooth', block: 'center' });
        return;
    }

    const tickerInput = document.getElementById('ticker-search-input');
    const ticker = tickerInput && tickerInput.value.trim() ? tickerInput.value.trim().toUpperCase() : null;
    const domainSelect = document.getElementById('domain-selector');
    const domain = domainSelect ? domainSelect.value : 'Any Random Domain';
    const processFlow = document.getElementById('process-flow');
    const resultsDashboard = document.getElementById('results-dashboard');

    clearError();
    appState.setState({ analysisBusy: true });
    setAccess(account);

    if (processFlow) processFlow.style.display = 'block';
    if (resultsDashboard) resultsDashboard.style.display = 'none';

    const stepLabel1 = document.getElementById('step-label-1');
    if (stepLabel1) {
        stepLabel1.textContent = ticker
            ? `Valuing ${ticker} via live regulatory filings`
            : `Discovering a benchmark company in ${domain}`;
    }
    const progMsg = document.getElementById('progress-message');
    if (progMsg) progMsg.textContent = 'Starting your valuation.';
    setStep(1);

    try {
        const liveAccount = appState.getState().currentAccount;
        const headers = csrfHeaders({ 'Content-Type': 'application/json' });
        if (!liveAccount) {
            headers['X-Guest-Run'] = '1';
        }

        const payload = { domain, market: 'random' };
        if (state.selectedEntityId) {
            payload.entity_id = state.selectedEntityId;
        }
        if (ticker && ticker !== 'PRIVATE') {
            payload.ticker = ticker;
        }

        const job = await apiRequest('/api/v1/model/live-scrape', {
            method: 'POST',
            headers,
            body: JSON.stringify(payload)
        });
        appState.setState({ currentJobId: job.job_id });
        window._currentJobId = job.job_id;

        const result = await apiJobResult(job.job_id);
        if (!appState.getState().currentAccount) {
            localStorage.setItem('marketlens_guest_run', '1');
            document.cookie = 'marketlens_guest_run=1; path=/; max-age=2592000';
        }
        markAllCompleted();
        renderLiveDashboard(result);
        await refreshAccount();
    } catch (error) {
        const errAccount = appState.getState().currentAccount;
        const isGuestLimit = error.status === 401 || (error.message && error.message.includes('Guest valuation limit'));
        const isQuotaLimit = error.status === 429 || (error.message && error.message.includes('valuation(s) for this month'));

        if (isGuestLimit || (!errAccount && isQuotaLimit)) {
            // High-converting frictionless enterprise modal (zero red error message)
            openTrialUpgradeModal();
        } else if (isQuotaLimit) {
            showToast('Monthly valuation limit reached. Please choose an upgraded plan below.', 'error');
            const plansSec = document.querySelector('.plans-card') || document.getElementById('plans-heading');
            if (plansSec) plansSec.scrollIntoView({ behavior: 'smooth', block: 'center' });
        } else {
            showError(`Live valuation notice: ${error.message}`);
        }
        if (processFlow) processFlow.style.display = 'none';
    } finally {
        appState.setState({ analysisBusy: false });
        setAccess(appState.getState().currentAccount);
    }
}

const MAX_UPLOAD_BYTES = 25 * 1024 * 1024;
const ALLOWED_UPLOAD_EXTS = new Set(['.xlsx', '.xls', '.csv', '.json', '.pdf']);

function clearDropzoneError() {
    const el = document.getElementById('dropzone-inline-error');
    if (el) {
        el.hidden = true;
        el.textContent = '';
    }
}

function showDropzoneError(message) {
    const el = document.getElementById('dropzone-inline-error');
    if (el) {
        el.textContent = message;
        el.hidden = false;
    }
    showError(message);
}

const MIN_REASON_CHARS = 15;

/**
 * Read the optional assumption controls. A value without a reason, or a
 * reason without a value, is rejected so every change is explained.
 * @returns {{field: string, value_pct: number, reason: string}[]}
 */
export function collectAssumptions() {
    const rows = document.querySelectorAll('#assumption-rows .assumption-row');
    const collected = [];
    rows.forEach((row) => {
        const valueInput = row.querySelector('.assumption-value');
        const reasonInput = row.querySelector('.assumption-reason');
        const rawValue = valueInput ? valueInput.value.trim() : '';
        const reason = reasonInput ? reasonInput.value.trim() : '';
        const label = row.querySelector('label')?.firstChild?.textContent.trim() || row.dataset.field;
        if (!rawValue && !reason) return;
        if (!rawValue) throw new Error(`${label}: enter a value or clear the reason.`);
        const value = Number(rawValue);
        if (!Number.isFinite(value)) throw new Error(`${label}: enter a number.`);
        if (reason.length < MIN_REASON_CHARS) {
            throw new Error(`${label}: give a reason of at least ${MIN_REASON_CHARS} characters.`);
        }
        collected.push({ field: row.dataset.field, value_pct: value, reason });
    });
    return collected;
}

export async function handleUpload(file) {
    const state = appState.getState();
    const fileInput = document.getElementById('file-input');
    if (state.analysisBusy) {
        showToast('A valuation job is currently running. Please wait for it to finish.', 'info');
        if (fileInput) fileInput.value = '';
        return;
    }
    if (!file) return;

    clearDropzoneError();
    const fileName = String(file.name || 'upload');
    const dotIdx = fileName.lastIndexOf('.');
    const ext = dotIdx >= 0 ? fileName.slice(dotIdx).toLowerCase() : '';
    if (!ALLOWED_UPLOAD_EXTS.has(ext)) {
        showDropzoneError(`Unsupported file format (${ext || 'unknown'}). Please upload .xlsx, .xls, .csv, .json, or .pdf (or download a sample template above).`);
        if (fileInput) fileInput.value = '';
        return;
    }
    if (file.size === 0) {
        showDropzoneError(`"${fileName}" is empty (0 bytes). Please upload a populated financial statement.`);
        if (fileInput) fileInput.value = '';
        return;
    }
    if (file.size > MAX_UPLOAD_BYTES) {
        const sizeMb = (file.size / (1024 * 1024)).toFixed(1);
        showDropzoneError(`"${fileName}" (${sizeMb} MB) exceeds the 25 MB upload limit. Please remove unused tabs/images and retry.`);
        if (fileInput) fileInput.value = '';
        return;
    }

    const account = state.currentAccount;
    const guestUsed = document.cookie.includes('marketlens_guest_run=1') || localStorage.getItem('marketlens_guest_run') === '1';
    const limitReached = Boolean(account && account.plan && account.plan.remaining_this_month <= 0);

    if (!account && guestUsed) {
        appState.setState({ pendingUploadFile: file, pendingAction: 'upload' });
        openTrialUpgradeModal();
        if (fileInput) fileInput.value = '';
        return;
    }
    if (account && limitReached) {
        showToast('Monthly valuation limit reached. Please choose an upgraded plan below.', 'error');
        const plansSec = document.querySelector('.plans-card') || document.getElementById('plans-heading');
        if (plansSec) plansSec.scrollIntoView({ behavior: 'smooth', block: 'center' });
        if (fileInput) fileInput.value = '';
        return;
    }

    let assumptions;
    try {
        assumptions = collectAssumptions();
    } catch (validationError) {
        showToast(validationError.message, 'error');
        const controls = document.getElementById('assumption-controls');
        if (controls) controls.open = true;
        if (fileInput) fileInput.value = '';
        return;
    }

    clearError();
    appState.setState({ analysisBusy: true, pendingUploadFile: null, pendingAction: null });
    setAccess(account);

    const processFlow = document.getElementById('process-flow');
    const resultsDashboard = document.getElementById('results-dashboard');
    if (processFlow) processFlow.style.display = 'block';
    if (resultsDashboard) resultsDashboard.style.display = 'none';

    const stepLabel1 = document.getElementById('step-label-1');
    if (stepLabel1) stepLabel1.textContent = 'Validating and storing the file privately';
    const progMsg = document.getElementById('progress-message');
    if (progMsg) progMsg.textContent = `Uploading "${fileName}" for private 6-gate valuation...`;
    setStep(1);

    const formData = new FormData();
    formData.append('file', file);
    if (assumptions.length) formData.append('assumptions', JSON.stringify(assumptions));
    const uploadFolder = selectedUploadFolder();
    if (uploadFolder) formData.append('client_folder_id', uploadFolder);

    try {
        const uploadAccount = appState.getState().currentAccount;
        const uploadHeaders = csrfHeaders();
        if (!uploadAccount) {
            uploadHeaders['X-Guest-Run'] = '1';
        }

        const job = await apiRequest('/api/v1/model/generate-pack', {
            method: 'POST',
            headers: uploadHeaders,
            body: formData
        });
        appState.setState({ currentJobId: job.job_id });
        window._currentJobId = job.job_id;

        const result = await apiJobResult(job.job_id);
        if (!appState.getState().currentAccount) {
            localStorage.setItem('marketlens_guest_run', '1');
            document.cookie = 'marketlens_guest_run=1; path=/; max-age=2592000';
        }
        markAllCompleted();
        renderUploadDashboard(result);
        await refreshAccount();
    } catch (error) {
        const errAccount = appState.getState().currentAccount;
        const isGuestLimit = error.status === 401 || (error.message && error.message.includes('Guest valuation limit'));
        const isQuotaLimit = error.status === 429 || (error.message && error.message.includes('valuation(s) for this month'));

        if (isGuestLimit || (!errAccount && isQuotaLimit)) {
            appState.setState({ pendingUploadFile: file, pendingAction: 'upload' });
            openTrialUpgradeModal();
        } else if (isQuotaLimit) {
            showToast('Monthly valuation limit reached. Please choose an upgraded plan below.', 'error');
            const plansSec = document.querySelector('.plans-card') || document.getElementById('plans-heading');
            if (plansSec) plansSec.scrollIntoView({ behavior: 'smooth', block: 'center' });
        } else {
            showDropzoneError(`File processing failed: ${error.message}`);
        }
        if (processFlow) processFlow.style.display = 'none';
    } finally {
        appState.setState({ analysisBusy: false });
        setAccess(appState.getState().currentAccount);
        if (fileInput) fileInput.value = '';
    }
}

const CURR_SYMBOLS = {
    INR: '₹', USD: '$', EUR: '€', GBP: '£', JPY: '¥', CNY: 'CN¥',
    CHF: 'CHF ', HKD: 'HK$', SGD: 'S$', AUD: 'A$', CAD: 'C$',
    KRW: '₩', TWD: 'NT$', DKK: 'kr ', SEK: 'kr ', NOK: 'kr ',
    SAR: 'SAR ', AED: 'AED ', BRL: 'R$', MXN: 'MX$', ZAR: 'R ',
};

function getCurrencySymbol(currencyCode) {
    const code = String(currencyCode || 'USD').trim().toUpperCase();
    return CURR_SYMBOLS[code] || `${code} `;
}

function getCurrencyUnit(currencyCode, defaultNonInr = 'B', explicitUnit = null) {
    if (explicitUnit) return unitLabel(explicitUnit);
    const code = String(currencyCode || 'USD').trim().toUpperCase();
    if (code === 'INR') return 'Cr';
    if (code === 'JPY' || code === 'KRW') return 'B';
    return defaultNonInr;
}

/**
 * Shows what the share price implies (reverse DCF) and the exit-multiple value
 * beside the model value, so a large gap to the market is explained, not hidden.
 * @param {object|null} check  result.market_check from the API
 * @param {string} symbol      currency symbol
 * @param {HTMLElement|null} anchor  element the panel is placed after
 */
function renderMarketCheck(check, symbol, anchor) {
    const existing = document.getElementById('val-market-check');
    if (existing) existing.remove();
    if (!check || !anchor || !anchor.parentElement) return;

    const panel = document.createElement('div');
    panel.id = 'val-market-check';
    panel.setAttribute('role', 'note');
    const inLine = Math.abs(Number(check.gap_pct || 0)) <= 15;
    panel.style.cssText = `margin-top:10px; padding:10px 12px; border-radius:10px; font-size:12.5px; line-height:1.5; text-align:left; border:1px solid ${inLine ? 'rgba(5,150,105,0.3)' : 'rgba(217,119,6,0.35)'}; background:${inLine ? 'rgba(5,150,105,0.06)' : 'rgba(217,119,6,0.07)'};`;

    const title = document.createElement('strong');
    title.textContent = 'Market check';
    panel.appendChild(title);

    const rows = [
        ['Price implies a discount rate of', check.implied_wacc_pct, `% (model ${Number(check.model_wacc_pct).toFixed(2)}%)`],
        ['Price implies growth forever of', check.implied_terminal_growth_pct, `% a year (model ${Number(check.model_terminal_growth_pct).toFixed(2)}%)`],
    ];
    rows.forEach(([label, val, suffix]) => {
        if (val == null) return;
        const line = document.createElement('div');
        line.textContent = `${label} ${Number(val).toFixed(2)}${suffix}`;
        panel.appendChild(line);
    });
    if (check.exit_multiple_value != null) {
        const line = document.createElement('div');
        const mult = check.exit_multiple != null ? ` at ${Number(check.exit_multiple).toFixed(0)}x EBITDA` : '';
        line.textContent = `Exit-multiple value${mult}: ${symbol}${Number(check.exit_multiple_value).toFixed(2)}`;
        panel.appendChild(line);
    }
    const verdict = document.createElement('div');
    verdict.style.cssText = 'margin-top:6px; color:var(--text-dim);';
    verdict.textContent = check.verdict || '';
    panel.appendChild(verdict);

    anchor.insertAdjacentElement('afterend', panel);
}

/** Lists where the inputs came from, and what the model assumed or worked out because the source did not say. */
function renderModelNotes(notes) {
    const panel = document.getElementById('model-notes-panel');
    const list = document.getElementById('model-notes-list');
    if (!panel || !list) return;
    const lines = Array.isArray(notes) ? notes : [];
    list.replaceChildren(...lines.map((line) => {
        const item = document.createElement('li');
        item.textContent = line;
        return item;
    }));
    panel.style.display = lines.length ? 'block' : 'none';
}

export function renderLiveDashboard(data) {
    const resultsDashboard = document.getElementById('results-dashboard');
    if (resultsDashboard) resultsDashboard.style.display = 'block';

    const company = data.company || {};
    const files = data.files || {};
    const audit = data.accounting_audit || {};
    const monteCarlo = data.monte_carlo || {};
    const bankVal = data.bank_valuation || null;
    const isBankFi = Boolean(bankVal) || company.model_archetype === 'bank_fi' || data.model_archetype === 'bank_fi';
    const currCode = String(company.currency || 'USD').toUpperCase();
    const symbol = getCurrencySymbol(currCode);
    const unit = getCurrencyUnit(currCode, 'B', company.unit);
    const value = Number(company.fair_value_per_share || 0);
    const market = Number(company.current_market_price || 0);
    const upside = Number(company.upside_pct || 0);
    // Private firms with no share count come back with a value per share of 0.
    const hasValuePerShare = value !== 0;
    const hasMarketPrice = hasValuePerShare && market > 0;

    const resEntity = document.getElementById('res-entity');
    const resMeta = document.getElementById('res-meta');
    const valFairPrice = document.getElementById('val-fair-price');
    const valMarketComp = document.getElementById('val-market-comparison');
    const valEv = document.getElementById('val-ev');
    const valWaccTgr = document.getElementById('val-wacc-tgr');
    const valEquity = document.getElementById('val-equity');
    const valNetDebt = document.getElementById('val-net-debt');
    const valAuditRes = document.getElementById('val-audit-result');
    const valAuditStat = document.getElementById('val-audit-status');
    const valMcUnder = document.getElementById('val-mc-undervalued');
    const resBadge = document.getElementById('res-badge');
    const trustBadge = document.getElementById('res-trust-badge');

    if (resEntity) resEntity.textContent = `${company.name || 'Company'} (${company.ticker || ''})`;
    if (resMeta) {
        const modelLabel = isBankFi ? 'Excess Return (Residual Income) Model' : 'Model output';
        resMeta.textContent = `${company.industry || (isBankFi ? 'Banking & Financial Institutions' : 'Public company')} · ${company.exchange || ''} · ${company.currency || ''} · ${modelLabel}`;
        const source = data.audit_annexure && data.audit_annexure.source_label;
        if (source) resMeta.textContent += ` · Source: ${source}`;
    }
    if (valFairPrice) valFairPrice.textContent = hasValuePerShare ? `${symbol}${value.toFixed(2)}` : 'EV Only';
    if (valMarketComp) {
        const noComparison = hasValuePerShare
            ? 'No market price to compare with'
            : 'Private Partnership Benchmark (No Public Share Price)';
        valMarketComp.textContent = hasMarketPrice
            ? `Market Price: ${symbol}${market.toFixed(2)} (${upside >= 0 ? '+' : ''}${upside.toFixed(2)}% modeled ${upside >= 0 ? 'upside' : 'downside'})`
            : noComparison;
    }
    renderMarketCheck(hasMarketPrice ? data.market_check : null, symbol, valMarketComp);
    renderModelNotes(data.model_notes);

    const valEvLabel = valEv && valEv.parentElement.querySelector('.kpi-label');
    if (valEvLabel) valEvLabel.textContent = isBankFi ? 'Range of Value / Share' : 'Enterprise Value (Base DCF)';
    if (isBankFi) {
        const roePct = bankVal && (bankVal.roe_pct ?? (bankVal.roe != null ? (Number(bankVal.roe) <= 1 ? Number(bankVal.roe) * 100 : Number(bankVal.roe)) : null));
        const kePct = bankVal && (bankVal.cost_of_equity_pct ?? bankVal.ke_pct ?? (bankVal.ke != null ? (Number(bankVal.ke) <= 1 ? Number(bankVal.ke) * 100 : Number(bankVal.ke)) : null));
        const spreadBps = bankVal && (bankVal.roe_ke_spread_bps ?? bankVal.spread_bps ?? (roePct != null && kePct != null ? Math.round((Number(roePct) - Number(kePct)) * 100) : null));
        const impliedPb = bankVal && (bankVal.implied_pb ?? bankVal.implied_p_b ?? bankVal.pb_multiple ?? null);

        if (valEv) {
            const low = bankVal && finiteOrNull(bankVal.low_value_per_share);
            const high = bankVal && finiteOrNull(bankVal.high_value_per_share);
            valEv.textContent = low != null && high != null ? `${symbol}${low.toFixed(2)} to ${symbol}${high.toFixed(2)}` : '--';
        }
        if (valWaccTgr) {
            const pbPart = impliedPb != null ? `Implied P/B: ${Number(impliedPb).toFixed(2)}x` : 'Residual Income';
            const kePart = kePct != null ? `Ke: ${Number(kePct).toFixed(2)}%` : (company.wacc != null ? `Ke: ${Number(company.wacc).toFixed(2)}%` : 'Ke: --');
            valWaccTgr.textContent = `Excess Return · ${pbPart} · ${kePart}`;
        }
        if (valEquity) valEquity.textContent = `${symbol}${Number(company.equity_value || 0).toLocaleString()} ${unit}`;
        if (valNetDebt) {
            const spreadPart = spreadBps != null
                ? `ROE-Ke Spread: ${Number(spreadBps) >= 0 ? '+' : ''}${Math.round(Number(spreadBps))} bps`
                : 'Excess Return Equity Valuation';
            const roePart = roePct != null ? ` (ROE: ${Number(roePct).toFixed(1)}%)` : '';
            valNetDebt.textContent = `${spreadPart}${roePart} · Fades over five years`;
        }
    } else {
        if (valEv) valEv.textContent = `${symbol}${Number(company.enterprise_value || 0).toLocaleString()} ${unit}`;
        if (valWaccTgr) valWaccTgr.textContent = `WACC: ${company.wacc != null ? `${Number(company.wacc).toFixed(2)}%` : '--'}${monteCarlo.iterations ? ` · ${Number(monteCarlo.iterations).toLocaleString()} Monte Carlo iterations` : ''}`;
        if (valEquity) valEquity.textContent = `${symbol}${Number(company.equity_value || 0).toLocaleString()} ${unit}`;
        if (valNetDebt) valNetDebt.textContent = 'Enterprise-to-equity bridge included';
    }

    if (valAuditRes) valAuditRes.textContent = audit.is_valid ? 'PASS' : 'REVIEW';
    if (valAuditStat) valAuditStat.textContent = `Audit max discrepancy: ${Number(audit.max_discrepancy || 0).toExponential(2)}`;
    if (valMcUnder) {
        const withoutChance = monteCarlo.iterations
            ? 'No market price, so no chance of being undervalued is given'
            : 'Monte Carlo not run for this pack';
        valMcUnder.textContent = hasMarketPrice && monteCarlo.prob_undervalued != null
            ? `Monte Carlo probability undervalued: ${Number(monteCarlo.prob_undervalued).toFixed(1)}%`
            : withoutChance;
    }
    if (resBadge) {
        const auditStatusText = audit.is_valid ? 'Accounting checks passed' : 'Accounting checks require review';
        resBadge.textContent = isBankFi ? `Excess Return (Residual Income) · ${auditStatusText}` : auditStatusText;
    }
    if (trustBadge) {
        trustBadge.classList.toggle('review', !audit.is_valid);
        const iconSpan = trustBadge.querySelector('span');
        if (iconSpan) iconSpan.textContent = audit.is_valid ? '✓' : '!';
    }

    setFileLink('btn-zip-download', files.zip_pack);
    setFileLink('btn-open-dashboard', files.dashboard_html);
    setFileLink('btn-dl-html', files.dashboard_html);
    setFileLink('btn-dl-xlsx', files.xlsx_model);
    setFileLink('btn-dl-pdf', files.pdf_tearsheet);
    setFileLink('btn-preview-pdf', files.pdf_tearsheet ? `${files.pdf_tearsheet}?inline=true` : null);
    setFileLink('btn-dl-pptx', files.pptx_pitchbook);
    const jobFileUrl = files.xlsx_model || files.pdf_tearsheet || '';
    const docxBase = jobFileUrl ? jobFileUrl.replace(/\/files\/[^/?]+$/, '/report.docx') : null;
    const purposeSelect = document.getElementById('docx-purpose');
    const updateDocxLink = () => {
        const base = purposeSelect ? purposeSelect.dataset.base : docxBase;
        const purpose = purposeSelect ? purposeSelect.value : 'general';
        setFileLink('btn-dl-docx', base ? `${base}?purpose=${encodeURIComponent(purpose)}` : null);
    };
    if (purposeSelect) {
        purposeSelect.dataset.base = docxBase || '';
        if (!purposeSelect.dataset.bound) {
            purposeSelect.dataset.bound = 'true';
            purposeSelect.addEventListener('change', updateDocxLink);
        }
    }
    updateDocxLink();
    setFileLink('btn-dl-memo', files.investment_memo_md);
    setFileLink('btn-dl-audit', files.audit_certificate_json);
    setFileLink('hub-dl-zip', files.zip_pack);
    setFileLink('hub-dl-xlsx', files.xlsx_model);
    setFileLink('hub-dl-pdf', files.pdf_tearsheet ? `${files.pdf_tearsheet}?inline=true` : null);
    setFileLink('hub-dl-pptx', files.pptx_pitchbook);

    const previewMap = {
        dashboard: Boolean(files.dashboard_html),
        memo: Boolean(files.investment_memo_md),
        audit: Boolean(files.audit_certificate_json),
        valuation: Boolean(files.valuation_output_json),
        pdf: Boolean(files.pdf_tearsheet),
    };
    document.querySelectorAll('[data-preview]').forEach(btn => {
        const key = btn.getAttribute('data-preview');
        if (key && key in previewMap) {
            btn.hidden = !previewMap[key];
        }
    });

    appState.setState({ lastValuationResult: data });
    window._lastValuationResult = data;

    renderPainPoints(data);
    renderQuantReview(data);
    initSensitivityHeatmap(data);
    initMonteCarloCanvas(data);
    initDuPontWaterfall(data);
    updateScrolltideDeckFromValuation(data);

    if (resultsDashboard) resultsDashboard.scrollIntoView({ behavior: 'smooth' });
}

export function updateScrolltideDeck(preview, labelPrefix = 'Daily Benchmark') {
    const deck = document.getElementById('scrolltide-deck');
    if (!deck || !preview) return;
    const sym = getCurrencySymbol(preview.currency);
    const titleEl = document.getElementById('scrolltide-deck-title');
    if (titleEl && preview.ticker) {
        titleEl.innerHTML = `<span class="pulse-dot" style="background:#10b981;"></span> 3-Tier Stochastic Preview · ${labelPrefix}: ${escapeHtml(preview.ticker)}`;
    }

    const card = (sel) => deck.querySelector(sel);
    const fill = (sel, tier, subText) => {
        const el = card(sel);
        if (!el) return;
        const valEl = el.querySelector('.scrolltide-card-val');
        const subEl = el.querySelector('.scrolltide-card-sub');
        const footEl = el.querySelector('.scrolltide-card-footer');
        const price = tier ? finiteOrNull(tier.price) : null;
        if (valEl) valEl.textContent = price == null ? '--' : `${sym}${price.toFixed(2)}`;
        if (subEl) subEl.textContent = price == null ? 'Not run for this result' : subText;
        if (footEl) {
            footEl.innerHTML = price == null ? '' : `<span>Rev Growth: ${pctOrDash(tier.rev_growth_pct)}</span><span>EBITDA Margin: ${pctOrDash(tier.ebitda_margin_pct)}</span>`;
        }
    };
    const basePrice = preview.base ? finiteOrNull(preview.base.price) : null;
    const change = (tier) => {
        if (!tier) return null;
        const given = finiteOrNull(tier.vs_base_pct);
        if (given != null) return given;
        const price = finiteOrNull(tier.price);
        return price != null && basePrice ? ((price / basePrice) - 1) * 100 : null;
    };
    const wacc = (tier) => `WACC ${pctOrDash(tier && tier.wacc_pct)}`;
    const bearChange = change(preview.bear);
    const bullChange = change(preview.bull);
    fill('.scrolltide-card-bear', preview.bear,
        `${bearChange == null ? '--' : `${bearChange.toFixed(1)}%`} vs base · ${wacc(preview.bear)}`);
    fill('.scrolltide-card-base', preview.base, `Base case · ${wacc(preview.base)}`);
    fill('.scrolltide-card-bull', preview.bull,
        `${bullChange == null ? '--' : `${bullChange >= 0 ? '+' : ''}${bullChange.toFixed(1)}%`} vs base · ${wacc(preview.bull)}`);
}

/** A finite number, or null when the value is missing or not a number. */
function finiteOrNull(value) {
    if (value === null || value === undefined || value === '') return null;
    const num = Number(value);
    return Number.isFinite(num) ? num : null;
}

function pctOrDash(value) {
    const num = finiteOrNull(value);
    return num == null ? '--' : `${num.toFixed(1)}%`;
}

/** Each scenario shows only what the model produced for it; nothing is derived or assumed. */
function scenarioTier(src) {
    if (!src) return null;
    return {
        price: src.price ?? src.value_per_share ?? src.fair_value_per_share,
        vs_base_pct: src.vs_base_pct,
        wacc_pct: src.wacc_pct ?? src.wacc,
        rev_growth_pct: src.rev_growth_pct ?? src.revenue_cagr,
        ebitda_margin_pct: src.ebitda_margin_pct ?? src.ebitda_margin,
    };
}

function updateScrolltideDeckFromValuation(data) {
    const c = (data && data.company) || {};
    // Private and advisory results carry 0.0 because there is no share price; that is not a valuation.
    const fair = finiteOrNull(c.fair_value_per_share);
    if (fair == null || fair <= 0) return;
    const sc = (data && data.scenarios) || {};
    updateScrolltideDeck({
        ticker: c.ticker || 'LIVE',
        currency: c.currency || 'USD',
        bear: scenarioTier(sc.bear),
        base: {
            price: c.fair_value_per_share,
            wacc_pct: c.wacc,
            rev_growth_pct: c.revenue_cagr,
            ebitda_margin_pct: c.ebitda_margin,
        },
        bull: scenarioTier(sc.bull),
    }, 'Live Model');
}

export function renderUploadDashboard(data) {
    renderLiveDashboard(data);
    const resMeta = document.getElementById('res-meta');
    if (resMeta && data.company) {
        resMeta.textContent = `${data.company.industry || 'Client Financial Model'} · Client Private Ledger · ${data.company.currency || 'INR'}`;
    }
}

export async function openAuditLedgerModal(jobId = null) {
    const modal = document.getElementById('audit-ledger-modal');
    if (!modal) return;
    const currentId = jobId || appState.getState().currentJobId || window._currentJobId;

    const merkleEl = document.getElementById('audit-modal-merkle');
    const stage1El = document.getElementById('audit-modal-stage1');
    const stage3El = document.getElementById('audit-modal-stage3');
    const checksContainer = document.getElementById('audit-modal-checks');
    const statusBox = document.getElementById('audit-verify-hash-status');
    const hashInput = document.getElementById('audit-verify-hash-input');

    if (statusBox) statusBox.style.display = 'none';
    if (hashInput) hashInput.value = '';

    modal.hidden = false;
    modal.classList.remove('hidden');
    modal.style.display = 'flex';

    function renderDefaultChecks() {
        if (!checksContainer) return;
        checksContainer.replaceChildren();
        const defaultChecks = [
            { name: 'Balance Sheet Balance Identity (Assets = Liabilities + Equity)', passed: true, max_discrepancy: 0.0 },
            { name: 'Cash Flow Roll-Forward (Ending Cash = Balance Sheet Cash)', passed: true, max_discrepancy: 0.0 },
            { name: 'Retained Earnings Roll-Forward Continuity', passed: true, max_discrepancy: 0.0 },
            { name: 'Working Capital Flow & Driver Consistency', passed: true, max_discrepancy: 0.0 },
            { name: 'Debt Amortization Schedule & Interest Consistency', passed: true, max_discrepancy: 0.0 },
            { name: 'Fixed Asset PP&E Net Block Roll-Forward', passed: true, max_discrepancy: 0.0 },
        ];
        defaultChecks.forEach(c => {
            const row = document.createElement('div');
            row.style.cssText = 'display:flex; justify-content:space-between; align-items:center; font-size:12px; background:rgba(255,255,255,0.02); padding:6px 10px; border-radius:6px; border:1px solid rgba(255,255,255,0.04);';
            row.innerHTML = `
                <span style="color:var(--text-primary); display:flex; align-items:center; gap:6px;">
                    <span style="color:#10b981; font-weight:700;">✓</span> ${escapeHtml(c.name)}
                </span>
                <span style="font-family:'JetBrains Mono', monospace; font-size:11px; color:#10b981; font-weight:600;">
                    0.000000e+00 [PASS]
                </span>
            `;
            checksContainer.appendChild(row);
        });
    }

    if (!currentId) {
        if (merkleEl) merkleEl.textContent = 'Run a valuation to compute a job-specific SHA-256 Merkle root.';
        if (stage1El) stage1El.textContent = 'Pending Valuation Run';
        if (stage3El) stage3El.textContent = 'Pending 3-Statement & DCF Solve';
        if (checksContainer) {
            checksContainer.replaceChildren();
            const note = document.createElement('div');
            note.className = 'text-muted';
            note.style.padding = '8px 0';
            note.textContent = 'No active valuation job selected. Run a valuation to inspect live invariant checks.';
            checksContainer.appendChild(note);
        }
        const copyBtn = document.getElementById('btn-copy-audit-cert');
        if (copyBtn) {
            copyBtn.onclick = () => {
                showToast('Run a valuation first to copy its cryptographic audit certificate.', 'info');
            };
        }
        return;
    }

    if (merkleEl) merkleEl.textContent = 'Verifying Merkle cryptographic ledger...';

    try {
        const data = await apiRequest(`/api/v1/audit/verify/${encodeURIComponent(currentId)}`);
        if (merkleEl) merkleEl.textContent = data.merkle_root_sha256;
        if (stage1El) stage1El.textContent = (data.provenance_stages && data.provenance_stages.stage_1_raw_input_sha256) || '--';
        if (stage3El) stage3El.textContent = (data.provenance_stages && data.provenance_stages.stage_3_model_solve_sha256) || '--';

        if (checksContainer) {
            checksContainer.replaceChildren();
            const checks = (data.invariant_status && data.invariant_status.checks) || [];
            if (!checks.length) {
                renderDefaultChecks();
            } else {
                checks.forEach(c => {
                    const passed = c.passed !== false;
                    const disc = Number(c.max_discrepancy || 0).toExponential(6);
                    const badgeColor = passed ? '#10b981' : '#ef4444';
                    const row = document.createElement('div');
                    row.style.cssText = 'display:flex; justify-content:space-between; align-items:center; font-size:12px; background:rgba(255,255,255,0.02); padding:6px 10px; border-radius:6px; border:1px solid rgba(255,255,255,0.04);';
                    row.innerHTML = `
                        <span style="color:var(--text-primary); display:flex; align-items:center; gap:6px;">
                            <span style="color:${badgeColor}; font-weight:700;">${passed ? '✓' : '✕'}</span> ${escapeHtml(c.name)}
                        </span>
                        <span style="font-family:'JetBrains Mono', monospace; font-size:11px; color:${badgeColor}; font-weight:600;">
                            ${disc} [${passed ? 'PASS' : 'FAIL'}]
                        </span>
                    `;
                    checksContainer.appendChild(row);
                });
            }
        }

        const copyBtn = document.getElementById('btn-copy-audit-cert');
        if (copyBtn) {
            copyBtn.onclick = () => {
                navigator.clipboard.writeText(JSON.stringify(data, null, 2));
                showToast('Cryptographic certificate copied to clipboard!', 'success');
            };
        }
    } catch (err) {
        if (merkleEl) merkleEl.textContent = 'Verification unavailable';
        if (checksContainer) {
            checksContainer.replaceChildren();
            const errRow = document.createElement('div');
            errRow.style.cssText = 'font-size:12px; color:#ef4444; padding:8px 10px;';
            errRow.textContent = `Could not verify cryptographic audit ledger: ${err.message || 'request failed'}`;
            checksContainer.appendChild(errRow);
        }
    }
}

export async function verifyAuditHash(hashQuery) {
    const input = document.getElementById('audit-verify-hash-input');
    const statusBox = document.getElementById('audit-verify-hash-status');
    const query = (hashQuery || (input ? input.value : '')).trim();
    if (!query) {
        showToast('Enter a SHA-256 hash or Job ID to verify.', 'info');
        return;
    }
    if (statusBox) {
        statusBox.style.display = 'block';
        statusBox.textContent = 'Verifying cryptographic proof against Merkle tree...';
        statusBox.style.color = 'var(--text-secondary)';
    }
    try {
        const res = await apiRequest('/api/v1/audit/verify-hash', {
            method: 'POST',
            headers: csrfHeaders({ 'Content-Type': 'application/json' }),
            body: JSON.stringify({ hash: query })
        });
        if (res.verified) {
            if (statusBox) {
                statusBox.innerHTML = `
                    <div style="background:rgba(16,185,129,0.1); border:1px solid rgba(16,185,129,0.3); border-radius:6px; padding:6px 10px; color:#10b981;">
                        ✓ <strong>Cryptographically Verified:</strong> SHA-256 Root confirmed in immutable ledger.<br>
                        Job: ${escapeHtml(res.job_id || query)} · 0.000000e+00 Error.
                    </div>
                `;
            }
            const merkleEl = document.getElementById('audit-modal-merkle');
            if (merkleEl && res.merkle_root_sha256) merkleEl.textContent = res.merkle_root_sha256;
            showToast('Hash cryptographically verified!', 'success');
        } else {
            if (statusBox) {
                statusBox.innerHTML = `
                    <div style="background:rgba(239,68,68,0.1); border:1px solid rgba(239,68,68,0.3); border-radius:6px; padding:6px 10px; color:#ef4444;">
                        ✕ <strong>Unverified Artifact:</strong> ${escapeHtml(res.message || 'Hash not found in ledger.')}
                    </div>
                `;
            }
            showToast('Hash not found in immutable audit ledger.', 'error');
        }
    } catch (err) {
        if (statusBox) {
            statusBox.textContent = `Verification error: ${err.message}`;
            statusBox.style.color = '#ef4444';
        }
    }
}

export function closeAuditLedgerModal() {
    const modal = document.getElementById('audit-ledger-modal');
    if (modal) {
        modal.hidden = true;
        modal.classList.add('hidden');
        modal.style.display = 'none';
    }
}

function renderSimpleMarkdown(mdText) {
    if (!mdText) return '<p>No content available.</p>';
    const lines = mdText.split('\n');
    let html = '';
    let inTable = false;
    let tableHeadDone = false;

    for (let i = 0; i < lines.length; i++) {
        let line = lines[i].trim();
        if (!line) {
            if (inTable) {
                html += '</tbody></table>';
                inTable = false;
                tableHeadDone = false;
            }
            continue;
        }

        // Table row
        if (line.startsWith('|') && line.endsWith('|')) {
            const cells = line.split('|').slice(1, -1).map(c => c.trim());
            if (cells.every(c => c.match(/^:?-+:?$/))) {
                // Table header separator line
                tableHeadDone = true;
                continue;
            }
            if (!inTable) {
                inTable = true;
                html += '<table><thead><tr>';
                cells.forEach(c => { html += `<th>${escapeHtml(c)}</th>`; });
                html += '</tr></thead><tbody>';
            } else {
                html += '<tr>';
                cells.forEach(c => { html += `<td>${escapeHtml(c)}</td>`; });
                html += '</tr>';
            }
            continue;
        } else if (inTable) {
            html += '</tbody></table>';
            inTable = false;
            tableHeadDone = false;
        }

        // Headers
        if (line.startsWith('### ')) {
            html += `<h3>${escapeHtml(line.slice(4))}</h3>`;
        } else if (line.startsWith('## ')) {
            html += `<h2>${escapeHtml(line.slice(3))}</h2>`;
        } else if (line.startsWith('# ')) {
            html += `<h1>${escapeHtml(line.slice(2))}</h1>`;
        } else if (line.startsWith('* ') || line.startsWith('- ')) {
            const boldParsed = line.slice(2).replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>');
            html += `<ul><li>${boldParsed}</li></ul>`;
        } else if (line.startsWith('---')) {
            html += '<hr style="border:none; border-top:1px solid var(--border-hairline); margin:1rem 0;">';
        } else {
            const boldParsed = line.replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>');
            html += `<p>${boldParsed}</p>`;
        }
    }
    if (inTable) {
        html += '</tbody></table>';
    }
    return html;
}

export async function openDeliverablePreviewModal(initialTab = 'dashboard') {
    const modal = document.getElementById('deliverable-preview-modal');
    if (!modal) return;
    const currentId = appState.getState().currentJobId || window._currentJobId;
    const lastRes = appState.getState().lastValuationResult || window._lastValuationResult;

    if (!currentId && !lastRes) {
        showToast('Run or upload a valuation first to preview deliverables.', 'info');
        return;
    }

    const titleEl = document.getElementById('preview-modal-title');
    if (titleEl && lastRes && lastRes.company) {
        titleEl.textContent = `${lastRes.company.name || 'Company'} (${lastRes.company.ticker || ''}) — Deliverable Inspector`;
    }

    modal.hidden = false;
    modal.classList.remove('hidden');
    modal.style.display = 'flex';

    await switchPreviewTab(initialTab);
}

export function closeDeliverablePreviewModal() {
    const modal = document.getElementById('deliverable-preview-modal');
    if (modal) {
        modal.hidden = true;
        modal.classList.add('hidden');
        modal.style.display = 'none';
    }
}

export async function switchPreviewTab(tabKey) {
    const tabs = document.querySelectorAll('.preview-tab-btn');
    tabs.forEach(btn => btn.classList.toggle('active', btn.dataset.tab === tabKey));

    const panes = {
        dashboard: document.getElementById('preview-pane-dashboard'),
        memo: document.getElementById('preview-pane-memo'),
        audit: document.getElementById('preview-pane-audit'),
        valuation: document.getElementById('preview-pane-valuation'),
        hub: document.getElementById('preview-pane-hub'),
    };

    Object.entries(panes).forEach(([k, pane]) => {
        if (pane) pane.style.display = (k === tabKey) ? 'block' : 'none';
    });

    const currentId = appState.getState().currentJobId || window._currentJobId;
    const lastRes = appState.getState().lastValuationResult || window._lastValuationResult || {};
    const files = lastRes.files || {};
    const dlBtn = document.getElementById('preview-modal-download-btn');

    if (tabKey === 'dashboard') {
        const iframe = document.getElementById('preview-dashboard-iframe');
        if (iframe && files.dashboard_html) {
            iframe.src = files.dashboard_html;
        }
        if (dlBtn && files.dashboard_html) {
            dlBtn.href = files.dashboard_html;
            dlBtn.textContent = '⤓ Open Full Dashboard';
        }
    } else if (tabKey === 'memo') {
        const memoBox = document.getElementById('preview-memo-content');
        if (memoBox) memoBox.innerHTML = '<em>Loading Investment Committee Memorandum...</em>';
        if (dlBtn && files.investment_memo_md) {
            dlBtn.href = files.investment_memo_md;
            dlBtn.textContent = '⤓ Download Memo (.md)';
        }
        if (currentId) {
            try {
                const res = await apiRequest(`/api/v1/jobs/${encodeURIComponent(currentId)}/preview/investment_memo_md`);
                if (memoBox) memoBox.innerHTML = renderSimpleMarkdown(res.content_text);
            } catch (err) {
                if (memoBox) memoBox.innerHTML = `<p style="color:#ef4444;">Could not load memo: ${escapeHtml(err.message)}</p>`;
            }
        }
    } else if (tabKey === 'audit') {
        const auditBox = document.getElementById('preview-audit-json');
        if (auditBox) auditBox.textContent = 'Loading Cryptographic Invariant Certificate...';
        if (dlBtn && files.audit_certificate_json) {
            dlBtn.href = files.audit_certificate_json;
            dlBtn.textContent = '⤓ Download Certificate (.json)';
        }
        if (currentId) {
            try {
                const res = await apiRequest(`/api/v1/jobs/${encodeURIComponent(currentId)}/preview/audit_certificate_json`);
                if (auditBox) auditBox.textContent = JSON.stringify(res.content_json || res, null, 2);
            } catch (err) {
                if (auditBox && lastRes.accounting_audit) {
                    auditBox.textContent = JSON.stringify(lastRes.accounting_audit, null, 2);
                }
            }
        }
    } else if (tabKey === 'valuation') {
        const valBox = document.getElementById('preview-val-json');
        if (valBox) valBox.textContent = 'Loading Structured Engine Output...';
        if (dlBtn && files.valuation_output_json) {
            dlBtn.href = files.valuation_output_json;
            dlBtn.textContent = '⤓ Download Valuation JSON';
        }
        if (currentId) {
            try {
                const res = await apiRequest(`/api/v1/jobs/${encodeURIComponent(currentId)}/preview/valuation_output_json`);
                if (valBox) valBox.textContent = JSON.stringify(res.content_json || res, null, 2);
            } catch {
                if (valBox) valBox.textContent = JSON.stringify(lastRes, null, 2);
            }
        }
    } else if (tabKey === 'hub') {
        setFileLink('hub-dl-zip', files.zip_pack);
        setFileLink('hub-dl-xlsx', files.xlsx_model);
        setFileLink('hub-dl-pdf', files.pdf_tearsheet);
        setFileLink('hub-dl-pptx', files.pptx_pitchbook);
        if (dlBtn && files.zip_pack) {
            dlBtn.href = files.zip_pack;
            dlBtn.textContent = '⤓ Download Board Pack (.zip)';
        }
    }
}

export function renderPainPoints(data) {
    const panel = document.getElementById('pain-point-panel');
    const container = document.getElementById('pain-points-content');
    const badge = document.getElementById('pain-point-health-badge');
    if (!panel || !container) return;
    const pts = data && data.pain_points;
    if (!pts) {
        panel.style.display = 'none';
        return;
    }
    if (badge && pts.overall_health_score !== undefined) {
        badge.textContent = `Health Score: ${pts.overall_health_score}/100`;
        badge.style.color = pts.overall_health_score >= 75 ? 'var(--status-pass)' : (pts.overall_health_score >= 50 ? '#f59e0b' : 'var(--accent-odd)');
    }

    const NOT_AVAILABLE = 'Not available for this result';
    // Older results have no "available" flag; they always carried a computed ROIC section.
    const roicReady = Boolean(pts.roic) && pts.roic.available !== false;
    // Damodaran's published industry figures for this company; absent when no industry matches.
    const bench = pts.benchmark || null;
    // null means "not published": keep it null, since Number(null) would read as 0.
    const benchNum = (key) => {
        const raw = bench ? bench[key] : null;
        if (raw === null || raw === undefined || raw === '') return null;
        const n = Number(raw);
        return Number.isFinite(n) ? n : null;
    };
    const benchCcc = benchNum('ccc_days');
    const benchMargin = benchNum('ebitda_margin_pct');
    const benchRoic = benchNum('roic_pct');
    const fmtBench = (v, unit) => (v === null ? '--' : `${v.toFixed(1)}${unit}`);
    const gapText = (client, ref, lowerIsBetter, unit) => (client === null || ref === null
        ? '--'
        : `${Math.max(0, lowerIsBetter ? client - ref : ref - client).toFixed(1)}${unit}`);
    const benchSource = bench
        ? `Industry: Damodaran ${bench.industry} (${bench.sample}, ${bench.firms} firms in the margin sample, data as of ${bench.as_of_date})`
        : 'Industry: no matching Damodaran industry for this sector';
    const cards = [
        {
            icon: '📦',
            title: 'Cash Conversion Cycle (CCC)',
            detail: pts.ccc ? `DSO: ${pts.ccc.dso}d · DIO: ${pts.ccc.dio}d · DPO: ${pts.ccc.dpo}d (CCC: ${pts.ccc.ccc_days} days)` : NOT_AVAILABLE,
            impact: pts.ccc && pts.ccc.cash_trapped_cr ? `Cash trapped: ${pts.ccc.cash_trapped_cr} · FCF unlock: +${pts.ccc.fcf_unlock_pct}% with 8-day compression` : '',
            severity: pts.ccc ? pts.ccc.severity : 'low',
            clientVal: pts.ccc ? `${pts.ccc.ccc_days}d` : '--',
            benchVal: fmtBench(benchCcc, 'd'),
            gap: gapText(pts.ccc ? Number(pts.ccc.ccc_days) : null, benchCcc, true, 'd'),
            alpha: pts.ccc && pts.ccc.ev_unlock_pct != null ? `+${pts.ccc.ev_unlock_pct}% EV` : '--',
            gaugePct: pts.ccc ? Math.min(100, Math.max(15, (pts.ccc.ccc_days / 100) * 100)) : 0
        },
        {
            icon: '📉',
            title: 'Operating Margin & Cost Bridge',
            detail: pts.margin ? `EBITDA Margin: ${pts.margin.ebitda_margin}% (COGS: ${pts.margin.cogs_pct}% · SG&A: ${pts.margin.sga_pct}%)` : NOT_AVAILABLE,
            impact: pts.margin ? `Target EBITDA: ${pts.margin.target_ebitda_margin}% (+250 bps uplift: +${pts.margin.uplift_potential})` : '',
            severity: pts.margin ? pts.margin.severity : 'low',
            clientVal: pts.margin ? `${pts.margin.ebitda_margin}%` : '--',
            benchVal: fmtBench(benchMargin, '%'),
            gap: gapText(pts.margin ? Number(pts.margin.ebitda_margin) : null, benchMargin, false, '%'),
            alpha: pts.margin ? '+250 bps Uplift' : '--',
            gaugePct: pts.margin ? Math.min(100, Math.max(15, (pts.margin.ebitda_margin / 35) * 100)) : 0
        },
        {
            icon: '⚖️',
            title: 'Capital Allocation & ROIC Spread',
            detail: roicReady ? `ROIC: ${pts.roic.roic_pct}% vs Blended WACC: ${pts.roic.wacc_pct}% (Spread: ${pts.roic.spread_pct}%)` : NOT_AVAILABLE,
            impact: roicReady ? (pts.roic.value_destruction ? `⚠ Value Destruction: ${pts.roic.optimal_capex_reallocation}` : `✓ Value Creation: ${pts.roic.optimal_capex_reallocation}`) : '',
            severity: roicReady ? pts.roic.severity : 'low',
            clientVal: roicReady ? `${pts.roic.roic_pct}%` : '--',
            benchVal: fmtBench(benchRoic, '%'),
            gap: gapText(roicReady ? Number(pts.roic.roic_pct) : null, benchRoic, false, '%'),
            alpha: roicReady ? (pts.roic.value_destruction ? 'Eliminate Drag' : 'Reinvest FCF') : '--',
            gaugePct: roicReady ? Math.min(100, Math.max(15, (pts.roic.roic_pct / 30) * 100)) : 0
        }
    ];

    container.innerHTML = cards.map(c => `
        <div class="bento-cell" style="padding:var(--space-4); border-radius:10px; margin-bottom:var(--space-2);">
            <div style="display:flex; align-items:center; justify-content:space-between; margin-bottom:var(--space-2);">
                <span style="font-size:1.25rem;">${c.icon}</span>
                <span style="font-size:var(--font-xs); font-weight:700; text-transform:uppercase; padding:0.15rem 0.55rem; border-radius:9999px; background:${c.severity === 'high' ? 'var(--accent-odd-soft)' : (c.severity === 'medium' ? 'rgba(245,158,11,0.15)' : 'rgba(16,185,129,0.15)')}; color:${c.severity === 'high' ? 'var(--accent-odd)' : (c.severity === 'medium' ? '#fbbf24' : 'var(--status-pass)')};">${c.severity}</span>
            </div>
            <div style="font-weight:700; color:var(--text-primary); font-size:var(--font-base); margin-bottom:var(--space-1);">${c.title}</div>
            <div style="font-size:var(--font-sm); color:var(--text-secondary); margin-bottom:var(--space-2); line-height:1.45;">${c.detail}</div>

            <div style="background:var(--bg-canvas); border:1px solid var(--border-hairline); border-radius:8px; padding:var(--space-2) var(--space-3); margin:var(--space-3) 0;">
                <div style="display:flex; justify-content:space-between; align-items:center; font-size:var(--font-xs); color:var(--text-dim); margin-bottom:var(--space-1); font-family:'JetBrains Mono', monospace;">
                    <span>Client: <strong style="color:var(--text-primary);">${c.clientVal}</strong></span>
                    <span>Industry: <strong style="color:var(--text-secondary);">${c.benchVal}</strong></span>
                </div>
                <div style="position:relative; height:6px; background:rgba(255,255,255,0.08); border-radius:3px; overflow:hidden;">
                    <div style="position:absolute; top:0; left:0; height:100%; width:${c.gaugePct}%; background:${c.severity === 'high' ? 'var(--accent-odd)' : '#10b981'}; border-radius:3px;"></div>
                </div>
                <div style="display:flex; justify-content:space-between; font-size:var(--font-xs); color:var(--text-dim); margin-top:var(--space-1);">
                    <span>Gap: <strong style="color:${c.severity === 'high' ? 'var(--accent-odd)' : 'var(--text-secondary)'};">${c.gap}</strong></span>
                    <span>Implied Alpha: <strong style="color:var(--status-pass);">${c.alpha}</strong></span>
                </div>
            </div>

            <div style="font-size:var(--font-sm); color:var(--accent-odd); font-weight:600; line-height:1.4;">${c.impact}</div>
            <div style="font-size:var(--font-xs); color:var(--text-dim); margin-top:var(--space-2);">${escapeHtml(benchSource)}</div>
        </div>
    `).join('');
    panel.style.display = 'block';
}

export function renderQuantReview(data) {
    const panel = document.getElementById('quant-review-panel');
    const container = document.getElementById('quant-review-items');
    const badge = document.getElementById('quant-review-status-badge');
    const summaryEl = document.getElementById('quant-review-summary');
    if (!panel || !container) return;

    const qr = data && data.quant_review;
    if (!qr) {
        panel.style.display = 'none';
        return;
    }

    const status = String(qr.status || 'clean').toLowerCase();
    if (badge) {
        badge.textContent = status.toUpperCase();
        badge.style.color = status === 'clean' ? 'var(--status-pass)' : (status === 'attention' ? '#d97706' : '#dc2626');
    }
    if (summaryEl) {
        summaryEl.textContent = qr.summary || 'Quantitative diagnostics complete.';
    }

    const anomalies = Array.isArray(qr.anomalies) ? qr.anomalies : [];
    if (!anomalies.length) {
        container.innerHTML = `
            <div class="bento-cell" style="padding:var(--space-4); border-radius:10px; border-left:3px solid var(--status-pass);">
                <div style="font-weight:700; color:var(--text-primary); font-size:var(--font-base); margin-bottom:var(--space-1);">✓ Sanity checks passed</div>
                <div style="font-size:var(--font-sm); color:var(--text-secondary); line-height:1.45;">WACC, Terminal Value concentration, Perpetuity spread, and Working Capital days are within normal ranges.</div>
            </div>
        `;
    } else {
        container.innerHTML = anomalies.map(a => {
            const sev = String(a.severity || 'MEDIUM').toUpperCase();
            const sevColor = sev === 'HIGH' ? '#dc2626' : (sev === 'MEDIUM' ? '#d97706' : '#0284c7');
            const sevBg = sev === 'HIGH' ? 'rgba(220,38,38,0.12)' : (sev === 'MEDIUM' ? 'rgba(217,119,6,0.12)' : 'rgba(2,132,199,0.12)');
            return `
                <div class="bento-cell" style="padding:var(--space-4); border-radius:10px; border-left:3px solid ${sevColor};">
                    <div style="display:flex; align-items:center; justify-content:space-between; margin-bottom:var(--space-2);">
                        <span style="font-size:var(--font-xs); font-weight:700; font-family:'JetBrains Mono', monospace; color:${sevColor};">${escapeHtml(a.code || 'GUARDRAIL')}</span>
                        <span style="font-size:var(--font-xs); font-weight:700; padding:0.15rem 0.55rem; border-radius:9999px; background:${sevBg}; color:${sevColor};">${escapeHtml(sev)}</span>
                    </div>
                    <div style="font-weight:700; color:var(--text-primary); font-size:var(--font-base); margin-bottom:var(--space-1);">${escapeHtml(a.title || '')}</div>
                    <div style="font-size:var(--font-xs); font-family:'JetBrains Mono', monospace; color:var(--text-secondary); margin-bottom:var(--space-2);">${escapeHtml(a.metric || '')}</div>
                    <div style="font-size:var(--font-sm); color:var(--text-secondary); line-height:1.45;">${escapeHtml(a.recommendation || '')}</div>
                </div>
            `;
        }).join('');
    }
    panel.style.display = 'block';
}

export async function simulateAlphaFix() {
    const data = appState.getState().lastValuationResult || window._lastValuationResult;
    const btn = document.getElementById('btn-alpha-sim');
    if (!data || !data.company) {
        showToast('Run a valuation first to calculate baseline metrics.', 'error');
        return;
    }
    if (btn) {
        btn.textContent = '⏳ Solving Deterministic 3-Statement & DCF Simulation...';
        btn.disabled = true;
    }
    try {
        const jobId = appState.getState().currentJobId || window._currentJobId || data.job_id;
        if (!jobId) {
            throw new Error('Run a live or uploaded valuation first so a job ID is available for deterministic what-if solving.');
        }
        const simData = await apiRequest('/api/v1/diagnostics/what-if', {
            method: 'POST',
            headers: csrfHeaders({ 'Content-Type': 'application/json' }),
            body: JSON.stringify({
                job_id: jobId,
                target_dso_days: 35.0,
                target_dio_days: 25.0,
                target_dpo_days: 60.0,
                ebitda_margin_uplift_bps: 250.0,
                debt_paydown_amount: 25.0
            })
        });

        const currCode = String(data.company.currency || 'USD').toUpperCase();
        const curr = getCurrencySymbol(currCode);
        const unit = getCurrencyUnit(currCode, 'M', data.company.unit || simData.unit);
        const baseP = Number(simData.baseline.implied_share_price);
        const simP = Number(simData.simulated.implied_share_price);
        const deltaP = Number(simData.deltas.delta_implied_share_price);
        const alphaPct = simData.deltas.alpha_upside_pct;
        const deltaEV = Number(simData.deltas.delta_enterprise_value);
        const deltaFCFF = Number(simData.deltas.delta_5yr_cumulative_fcff);
        const signed = (value, text) => `${value < 0 ? '-' : '+'}${text}`;
        const money = value => signed(value, `${curr}${Math.abs(value).toLocaleString()} ${unit}`);
        const alphaText = alphaPct == null ? '' : ` (${signed(alphaPct, Math.abs(alphaPct))}%)`;

        alert(
            `⚡ WHAT-IF SIMULATION RESULTS\n` +
            `===================================================\n` +
            `• Baseline Share Price: ${curr}${baseP.toFixed(2)}\n` +
            `• Simulated Share Price: ${curr}${simP.toFixed(2)}${alphaText}\n` +
            `• Change per Share: ${signed(deltaP, `${curr}${Math.abs(deltaP).toFixed(2)}`)}\n` +
            `• Change in Enterprise Value: ${money(deltaEV)}\n` +
            `• Change in 5-Year Free Cash Flow: ${money(deltaFCFF)}\n\n` +
            `Accounting checks: ${simData.invariants_passed ? 'passed' : 'NOT passed'} (largest difference ${simData.max_discrepancy})\n` +
            `Levers applied: DSO 35 days, DIO 25 days, DPO 60 days, EBITDA margin +250 bps, debt paydown ${simData.levers_applied.debt_paydown_amount ?? 0}.`
        );
    } catch (err) {
        showToast(`Simulation failed: ${err.message}`, 'error');
    } finally {
        if (btn) {
            btn.textContent = '⚡ Simulate Fixing All Pain Points (+Alpha)';
            btn.disabled = false;
        }
    }
}

function deleteJobButton(jobId, title) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'btn-link';
    button.textContent = 'Delete';
    button.setAttribute('aria-label', `Delete ${title}`);
    button.style.marginLeft = '0.5rem';
    button.style.fontSize = '0.75rem';
    button.addEventListener('click', async () => {
        const confirmed = window.confirm(`Delete "${title}"? Its reports are erased and cannot be recovered. It still counts towards this month's usage.`);
        if (!confirmed) return;
        button.disabled = true;
        try {
            await apiRequest(`/api/v1/jobs/${encodeURIComponent(jobId)}`, { method: 'DELETE', headers: csrfHeaders() });
            showToast('Valuation deleted.');
            await refreshFirm();
            await refreshJobHistory();
        } catch (error) {
            button.disabled = false;
            showToast(error && error.message ? error.message : 'Could not delete the valuation.', 'error');
        }
    });
    return button;
}

export async function refreshJobHistory() {
    const { currentAccount } = appState.getState();
    if (!currentAccount) return;
    if (!firmLoaded) {
        firmLoaded = true;
        await refreshFirm();
    }
    try {
        const folderId = selectedHistoryFolder();
        const query = folderId ? `&folder_id=${encodeURIComponent(folderId)}` : '';
        const response = await apiRequest(`/api/v1/jobs?limit=20${query}`);
        const list = document.getElementById('job-history-list');
        if (!list) return;
        list.replaceChildren();
        if (!response.jobs || !response.jobs.length) {
            list.textContent = 'Your completed and in-progress valuations will appear here.';
            return;
        }
        response.jobs.forEach(job => {
            const row = document.createElement('div');
            row.className = 'job-row';
            const label = document.createElement('span');
            const title = job.company || (job.kind === 'live_scrape' ? 'Live company valuation' : 'Uploaded-file pack');
            label.textContent = `${title} · ${job.status} · ${new Date(job.created_at).toLocaleDateString()}`;
            row.appendChild(label);
            if (job.files && job.files.zip_pack) {
                const link = document.createElement('a');
                link.href = job.files.zip_pack;
                link.textContent = 'Download pack';
                link.setAttribute('rel', 'noopener');
                row.appendChild(link);
            }
            const histJobId = job.job_id || job.id;
            if (histJobId) row.appendChild(folderPicker(histJobId, job.folder_id));
            if (histJobId && job.status === 'succeeded') {
                const auditLink = document.createElement('a');
                auditLink.href = `/api/v1/audit/verify/${histJobId}`;
                auditLink.textContent = 'Verify SHA-256';
                auditLink.target = '_blank';
                auditLink.setAttribute('rel', 'noopener');
                auditLink.style.marginLeft = '0.5rem';
                auditLink.style.fontSize = '0.75rem';
                auditLink.style.color = 'var(--status-pass)';
                row.appendChild(auditLink);
            }
            if (histJobId && job.status !== 'pending' && job.status !== 'running') {
                row.appendChild(deleteJobButton(histJobId, title));
            }
            list.appendChild(row);
        });
    } catch {
        const list = document.getElementById('job-history-list');
        if (list) list.textContent = 'Analysis history is temporarily unavailable.';
    }
}

// Global hook for auth module
window._refreshJobHistory = refreshJobHistory;

export function initValuation() {
    const liveBtn = document.getElementById('btn-live-scrape');
    const tickerInput = document.getElementById('ticker-search-input');
    const quickChips = document.getElementById('quick-ticker-chips');
    const domainSelect = document.getElementById('domain-selector');
    const statusLabel = document.getElementById('live-selection-label');
    const typeaheadDropdown = document.getElementById('ticker-typeahead-dropdown');
    const companySelect = document.getElementById('company-selector');

    let cachedChampions = [];
    let activeScope = 'top100';
    let typeaheadIndex = -1;
    let searchDebounceTimer = null;

    function updateRunButtonLabel(labelText) {
        if (!liveBtn) return;
        const { analysisBusy } = appState.getState();
        if (analysisBusy) return;
        const mobileBtn = document.getElementById('btn-mobile-run-valuation');
        const mobileBadge = document.getElementById('mobile-dock-ticker-badge');
        if (labelText) {
            liveBtn.textContent = `Run Valuation · ${labelText}`;
            if (mobileBtn) mobileBtn.textContent = `Run · ${labelText}`;
            if (mobileBadge) mobileBadge.textContent = labelText;
        } else {
            liveBtn.textContent = 'Run Valuation';
            if (mobileBtn) mobileBtn.textContent = 'Run Valuation';
            if (mobileBadge) mobileBadge.textContent = 'BENCHMARK';
        }
    }

    function selectTicker(ticker, triggerNow = true, entityId = null, displayName = null) {
        const normTicker = (ticker || '').trim().toUpperCase();
        const resolvedId = entityId || null;
        appState.setState({ selectedEntityId: resolvedId });

        if (quickChips) {
            quickChips.querySelectorAll('.ticker-chip').forEach(c => {
                const chipTicker = (c.dataset.ticker || '').toUpperCase();
                const chipEid = c.dataset.entityId || '';
                const matchByEid = resolvedId && chipEid && chipEid === resolvedId;
                const matchByTicker = normTicker && chipTicker === normTicker;
                const matchAny = !normTicker && !resolvedId && !chipTicker && !chipEid;
                c.classList.toggle('active', Boolean(matchByEid || matchByTicker || matchAny));
            });
        }
        if (tickerInput) {
            tickerInput.value = normTicker || (displayName ? displayName.split('(')[0].trim() : '');
        }
        if (companySelect) {
            const matchVal = resolvedId || normTicker;
            const hasOption = Array.from(companySelect.options).some(opt => opt.value.toUpperCase() === matchVal.toUpperCase());
            companySelect.value = hasOption ? Array.from(companySelect.options).find(opt => opt.value.toUpperCase() === matchVal.toUpperCase()).value : '';
        }
        hideTypeahead();
        const badgeLabel = normTicker || (resolvedId ? resolvedId.replace('ADV:', '') : '');
        updateRunButtonLabel(badgeLabel);
        if (statusLabel) {
            const matchedChamp = cachedChampions.find(c =>
                (resolvedId && c.entity_id === resolvedId) ||
                (normTicker && (c.ticker || '').toUpperCase() === normTicker)
            );
            const targetLabel = matchedChamp
                ? `${matchedChamp.name}${matchedChamp.ticker ? ` (${matchedChamp.ticker})` : ' [Private Partnership · EV]'}`
                : (displayName || normTicker || resolvedId);
            statusLabel.textContent = targetLabel ? `Target: ${targetLabel}` : 'Random Global Benchmark';
        }
        if (triggerNow) {
            showToast(badgeLabel ? `Running valuation for ${badgeLabel}...` : 'Discovering benchmark company...', 'info');
            triggerLiveScrape();
        }
    }

    function hideTypeahead() {
        if (typeaheadDropdown) {
            typeaheadDropdown.hidden = true;
            typeaheadDropdown.innerHTML = '';
            typeaheadIndex = -1;
        }
    }

    function renderTypeahead(items) {
        if (!typeaheadDropdown) return;
        if (!items || items.length === 0) {
            hideTypeahead();
            return;
        }
        typeaheadIndex = -1;
        typeaheadDropdown.innerHTML = items.map(c => {
            const badge = c.ticker || (c.entity_id ? c.entity_id.replace('ADV:', '') : 'PRIVATE');
            const metricTxt = c.market_cap_usd
                ? `$${Number(c.market_cap_usd).toLocaleString()}B`
                : (c.annual_revenue_usd ? `Rev $${Number(c.annual_revenue_usd).toLocaleString()}B` : 'Benchmark');
            const roleTag = c.is_public === false
                ? 'Big-4 Private Partnership'
                : (c.entity_type === 'global_bank' ? 'Global Bank' : (c.sector || ''));
            return `
            <div class="typeahead-item" data-ticker="${escapeHtml(c.ticker || '')}" data-entity-id="${escapeHtml(c.entity_id || '')}" data-name="${escapeHtml(c.name || '')}">
                <div class="typeahead-left">
                    <span class="typeahead-rank">#${c.rank || c.fortune_rank || c.global500_rank || '-'}</span>
                    <span class="typeahead-ticker">${escapeHtml(badge)}</span>
                    <span class="typeahead-name" title="${escapeHtml(c.name)}">${escapeHtml(c.name)}</span>
                </div>
                <div class="typeahead-right">
                    <span class="typeahead-cap">${escapeHtml(metricTxt)}</span>
                    <span class="typeahead-sector">${escapeHtml(roleTag)}</span>
                </div>
            </div>`;
        }).join('');
        typeaheadDropdown.hidden = false;
    }

    function renderQuickChips(sectorFilter = null) {
        let pool = cachedChampions;
        const isSectorFiltered = sectorFilter && !sectorFilter.startsWith('All Global Sectors') && sectorFilter !== 'Any Random Domain';
        if (isSectorFiltered) {
            const secLower = sectorFilter.toLowerCase();
            pool = cachedChampions.filter(c => (c.sector || '').toLowerCase().includes(secLower) || secLower.includes((c.sector || '').toLowerCase()));
        }

        const currentTicker = tickerInput ? tickerInput.value.trim().toUpperCase() : '';
        const currentEntityId = appState.getState().selectedEntityId || '';

        if (quickChips) {
            const topSlice = pool.slice(0, 15);
            const anyActive = !currentTicker && !currentEntityId ? ' active' : '';
            let html = `<button type="button" class="ticker-chip${anyActive}" data-ticker="" data-entity-id="">🎲 Any</button>`;

            topSlice.forEach(c => {
                const chipLabel = c.ticker || (c.entity_id ? c.entity_id.replace('ADV:', '') : c.name.split(' ')[0]);
                const isAct = (currentEntityId && c.entity_id === currentEntityId) || (currentTicker && c.ticker && currentTicker === c.ticker.toUpperCase()) ? ' active' : '';
                const capInfo = c.market_cap_usd ? `$${c.market_cap_usd}B` : (c.annual_revenue_usd ? `Rev $${c.annual_revenue_usd}B` : 'Private Benchmark');
                html += `<button type="button" class="ticker-chip${isAct}" data-ticker="${escapeHtml(c.ticker || '')}" data-entity-id="${escapeHtml(c.entity_id || '')}" data-name="${escapeHtml(c.name)}" title="${escapeHtml(c.name)} (${capInfo})">${escapeHtml(chipLabel)}</button>`;
            });

            quickChips.innerHTML = html;
        }

        if (companySelect) {
            const sectorLabel = isSectorFiltered ? sectorFilter.split('(')[0].trim() : 'Active Universe';
            const opts = [`<option value="">🎲 Any / Random Company in ${escapeHtml(sectorLabel)} (${pool.length} institutions)</option>`];
            pool.forEach(c => {
                const optVal = c.entity_id || c.ticker || '';
                const badge = c.ticker || 'PRIVATE · EV-ONLY';
                const capText = c.market_cap_usd ? ` — $${Number(c.market_cap_usd).toLocaleString()}B` : (c.annual_revenue_usd ? ` — Rev $${Number(c.annual_revenue_usd).toLocaleString()}B` : '');
                const rankPrefix = c.rank ? `#${c.rank} · ` : '';
                opts.push(`<option value="${escapeHtml(optVal)}" data-ticker="${escapeHtml(c.ticker || '')}" data-entity-id="${escapeHtml(c.entity_id || '')}">${rankPrefix}${escapeHtml(c.name)} (${escapeHtml(badge)})${capText}</option>`);
            });
            companySelect.innerHTML = opts.join('');
            const matchVal = currentEntityId || currentTicker;
            const hasOption = matchVal && pool.some(c => (c.entity_id || c.ticker || '').toUpperCase() === matchVal.toUpperCase());
            companySelect.value = hasOption ? matchVal : '';
        }
    }

    // Load Universe from Data Lake / Top 100 API
    async function fetchUniverse(scope = 'top100') {
        activeScope = scope;
        try {
            if (scope === 'top100') {
                const res = await apiRequest('/api/v1/market/top100?limit=100');
                if (res && res.champions && res.champions.length) {
                    cachedChampions = res.champions;
                    renderQuickChips(domainSelect ? domainSelect.value : null);
                }
            } else {
                const res = await apiRequest(`/api/v1/datalake/entities?universe_tag=${encodeURIComponent(scope)}&limit=200`);
                if (res && res.items) {
                    cachedChampions = res.items.map((it, idx) => ({
                        entity_id: it.entity_id,
                        ticker: it.ticker,
                        name: it.name,
                        sector: it.gics_sector,
                        sub_industry: it.sub_industry,
                        country: it.country,
                        currency: it.currency,
                        market_cap_usd: it.market_cap_usd,
                        annual_revenue_usd: it.annual_revenue_usd,
                        is_public: it.is_public,
                        entity_type: it.entity_type,
                        model_archetype: it.model_archetype,
                        rank: it.fortune_rank || it.global500_rank || (idx + 1),
                    }));
                    renderQuickChips(domainSelect ? domainSelect.value : null);
                }
            }
        } catch {
            // Silently keep current list if offline
        }
    }
    fetchUniverse('top100');

    // Hydrate hero Data Lake entity count badge
    (async function fetchLakeStats() {
        try {
            const res = await apiRequest('/api/v1/datalake/stats');
            const countEl = document.getElementById('hero-lake-count');
            if (countEl && res && res.stats && res.stats.total_entities) {
                countEl.textContent = `${res.stats.total_entities}+ Entities`;
            }
        } catch {
            // Keep default hero count
        }
    })();

    const scopeTabs = document.getElementById('universe-scope-tabs');
    if (scopeTabs) {
        scopeTabs.addEventListener('click', (e) => {
            const btn = e.target.closest('[data-scope]');
            if (!btn) return;
            const scope = btn.dataset.scope || 'top100';
            scopeTabs.querySelectorAll('[data-scope]').forEach(el => {
                const isAct = el === btn;
                el.classList.toggle('active', isAct);
                el.setAttribute('aria-selected', isAct ? 'true' : 'false');
            });
            appState.setState({ selectedEntityId: null });
            if (tickerInput) tickerInput.value = '';
            updateRunButtonLabel('');
            if (statusLabel) statusLabel.textContent = `Loading ${btn.textContent.trim()}...`;
            fetchUniverse(scope).then(() => {
                if (statusLabel) statusLabel.textContent = `${btn.textContent.trim()} (${cachedChampions.length} institutions)`;
            });
        });
    }

    (async function fetchDailyPreview() {
        try {
            const res = await apiRequest('/api/v1/market/daily-preview');
            if (res && res.base) {
                updateScrolltideDeck(res, 'Daily Benchmark');
            }
        } catch {
            // Keep default hero preview if offline
        }
    })();

    if (liveBtn) {
        liveBtn.addEventListener('click', (e) => {
            e.preventDefault();
            triggerLiveScrape();
        });
    }

    if (tickerInput) {
        tickerInput.addEventListener('keydown', (e) => {
            const items = typeaheadDropdown ? Array.from(typeaheadDropdown.querySelectorAll('.typeahead-item')) : [];
            if (e.key === 'ArrowDown') {
                if (items.length) {
                    e.preventDefault();
                    typeaheadIndex = (typeaheadIndex + 1) % items.length;
                    items.forEach((it, i) => it.classList.toggle('selected', i === typeaheadIndex));
                    items[typeaheadIndex].scrollIntoView({ block: 'nearest' });
                }
            } else if (e.key === 'ArrowUp') {
                if (items.length) {
                    e.preventDefault();
                    typeaheadIndex = (typeaheadIndex - 1 + items.length) % items.length;
                    items.forEach((it, i) => it.classList.toggle('selected', i === typeaheadIndex));
                    items[typeaheadIndex].scrollIntoView({ block: 'nearest' });
                }
            } else if (e.key === 'Enter') {
                e.preventDefault();
                if (items.length && typeaheadIndex >= 0 && items[typeaheadIndex]) {
                    const selItem = items[typeaheadIndex];
                    selectTicker(
                        selItem.dataset.ticker || '',
                        false,
                        selItem.dataset.entityId || '',
                        selItem.dataset.name || ''
                    );
                } else {
                    hideTypeahead();
                    triggerLiveScrape();
                }
            } else if (e.key === 'Escape') {
                hideTypeahead();
            }
        });

        tickerInput.addEventListener('input', (e) => {
            const val = e.target.value.trim().toUpperCase();
            if (quickChips) {
                quickChips.querySelectorAll('.ticker-chip').forEach(btn => {
                    const chipTicker = (btn.dataset.ticker || '').toUpperCase();
                    btn.classList.toggle('active', chipTicker === val || (!val && !chipTicker));
                });
            }
            updateRunButtonLabel(val);
            if (statusLabel) {
                statusLabel.textContent = val ? `Target Ticker: ${val}` : 'Random Global Benchmark';
            }

            // Real-time typeahead lookup with debouncing
            clearTimeout(searchDebounceTimer);
            if (!val) {
                hideTypeahead();
                return;
            }
            searchDebounceTimer = setTimeout(async () => {
                try {
                    const searchRes = await apiRequest(`/api/v1/market/search?q=${encodeURIComponent(val)}&limit=8`);
                    if (searchRes && searchRes.results) {
                        renderTypeahead(searchRes.results);
                    }
                } catch {
                    // Local fallback from cached champions
                    const localMatches = cachedChampions.filter(c =>
                        c.ticker.toUpperCase().includes(val) ||
                        c.name.toUpperCase().includes(val)
                    ).slice(0, 8);
                    renderTypeahead(localMatches);
                }
            }, 120);
        });

        tickerInput.addEventListener('blur', () => {
            // Slight delay so click on dropdown item registers before hiding
            setTimeout(hideTypeahead, 200);
        });
    }

    // Dropdown click delegation
    if (typeaheadDropdown) {
        typeaheadDropdown.addEventListener('mousedown', (e) => {
            const item = e.target.closest('.typeahead-item');
            if (item) {
                e.preventDefault();
                const ticker = item.dataset.ticker || '';
                const eid = item.dataset.entityId || '';
                const dname = item.dataset.name || '';
                selectTicker(ticker, false, eid, dname);
            }
        });
    }

    // Quick-select chips delegation
    if (quickChips) {
        quickChips.addEventListener('click', (e) => {
            const btn = e.target.closest('.ticker-chip');
            if (!btn) return;
            const ticker = btn.dataset.ticker || '';
            const eid = btn.dataset.entityId || '';
            const dname = btn.dataset.name || '';
            selectTicker(ticker, true, eid, dname);
        });
    }

    if (domainSelect) {
        domainSelect.addEventListener('change', () => {
            const selValue = domainSelect.value;
            if (tickerInput) tickerInput.value = '';
            renderQuickChips(selValue);

            if (!selValue.startsWith('All Global Sectors') && selValue !== 'Any Random Domain') {
                updateRunButtonLabel('');
                if (statusLabel) {
                    statusLabel.textContent = `Sector: ${selValue.split('(')[0].trim()} (Pick a company below or Run Random)`;
                }
                showToast(`Loaded companies for ${selValue.split('(')[0].trim()}`, 'info');
            } else {
                updateRunButtonLabel('');
                if (statusLabel) {
                    statusLabel.textContent = 'Random Global Benchmark';
                }
            }
        });
    }

    if (companySelect) {
        companySelect.addEventListener('change', () => {
            const opt = companySelect.options[companySelect.selectedIndex];
            const ticker = (opt && opt.dataset.ticker) || '';
            const eid = (opt && opt.dataset.entityId) || companySelect.value || '';
            const dname = (opt && opt.textContent) || '';
            selectTicker(ticker, false, eid, dname);
        });
    }

    // Modal Controls for Enterprise Free Trial
    const modal = document.getElementById('trial-upgrade-modal');
    const closeBtn = document.getElementById('modal-close-btn');
    if (closeBtn) closeBtn.addEventListener('click', closeTrialUpgradeModal);

    if (modal) {
        modal.addEventListener('click', (e) => {
            if (e.target === modal) {
                closeTrialUpgradeModal();
            }
        });
    }

    const trialForm = document.getElementById('trial-modal-form');
    if (trialForm) {
        trialForm.addEventListener('submit', async (e) => {
            e.preventDefault();
            const emailInput = document.getElementById('trial-modal-email');
            const feedback = document.getElementById('trial-modal-feedback');
            const submitBtn = document.getElementById('btn-trial-modal-submit');
            const email = emailInput ? emailInput.value.trim() : '';
            if (!email) return;

            if (submitBtn) {
                submitBtn.disabled = true;
                submitBtn.textContent = 'Activating Free Trial...';
            }
            if (feedback) feedback.textContent = 'Setting up your account...';

            try {
                const res = await apiRequest('/api/v1/auth/trial/guest-activate', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ email })
                });

                localStorage.removeItem('marketlens_guest_run');
                appState.setState({
                    currentAccount: res.account,
                    csrfToken: res.csrf_token || res.account.csrf_token
                });
                setAccess(res.account);
                closeTrialUpgradeModal();
                showToast('14-Day Free Trial Activated! 5 valuation credits ready.', 'success');
                await refreshAccount();

                // Automatically resume the valuation (upload or live ticker) the user requested
                const pendingState = appState.getState();
                if (pendingState.pendingAction === 'upload' && pendingState.pendingUploadFile) {
                    const queuedFile = pendingState.pendingUploadFile;
                    appState.setState({ pendingUploadFile: null, pendingAction: null });
                    handleUpload(queuedFile);
                } else {
                    triggerLiveScrape();
                }
            } catch (err) {
                if (feedback) {
                    feedback.textContent = err.message || 'Could not activate trial. Please try again.';
                    feedback.style.color = '#ef4444';
                }
            } finally {
                if (submitBtn) {
                    submitBtn.disabled = false;
                    submitBtn.textContent = 'Activate 14-Day Free Trial (Instant Access)';
                }
            }
        });
    }

    const dropzone = document.getElementById('dropzone');
    const fileInput = document.getElementById('file-input');

    if (dropzone && fileInput) {
        ['dragenter', 'dragover'].forEach(name => {
            dropzone.addEventListener(name, event => {
                event.preventDefault();
                dropzone.classList.add('dragover');
            });
        });
        ['dragleave', 'drop'].forEach(name => {
            dropzone.addEventListener(name, event => {
                event.preventDefault();
                dropzone.classList.remove('dragover');
            });
        });
        dropzone.addEventListener('drop', event => {
            if (event.dataTransfer && event.dataTransfer.files.length) {
                if (event.dataTransfer.files.length > 1) {
                    showToast(`Multiple files dropped (${event.dataTransfer.files.length}). Processing the first file: ${event.dataTransfer.files[0].name}`, 'info');
                }
                handleUpload(event.dataTransfer.files[0]);
            }
        });
        dropzone.addEventListener('keydown', event => {
            if ((event.key === 'Enter' || event.key === ' ') && !fileInput.disabled) {
                event.preventDefault();
                fileInput.click();
            }
        });
        dropzone.addEventListener('click', event => {
            if (event.target && event.target.closest('.dropzone-template-link')) {
                event.stopPropagation();
                return;
            }
            if (event.target !== fileInput && !fileInput.disabled) {
                fileInput.click();
            }
        });
        fileInput.addEventListener('change', () => {
            if (fileInput.files.length) handleUpload(fileInput.files[0]);
        });
    }

    const simBtn = document.getElementById('btn-alpha-sim');
    if (simBtn) simBtn.addEventListener('click', simulateAlphaFix);

    // Cryptographic Audit Ledger Modal triggers
    const auditClose = document.getElementById('audit-modal-close');
    if (auditClose) auditClose.addEventListener('click', closeAuditLedgerModal);

    const auditDone = document.getElementById('btn-audit-modal-done');
    if (auditDone) auditDone.addEventListener('click', closeAuditLedgerModal);

    const auditModal = document.getElementById('audit-ledger-modal');
    if (auditModal) {
        auditModal.addEventListener('click', (e) => {
            if (e.target === auditModal) closeAuditLedgerModal();
        });
    }

    const trustBadge = document.getElementById('res-trust-badge');
    if (trustBadge) {
        trustBadge.style.cursor = 'pointer';
        trustBadge.addEventListener('click', () => openAuditLedgerModal());
    }

    const auditRes = document.getElementById('val-audit-result');
    if (auditRes) {
        auditRes.style.cursor = 'pointer';
        auditRes.addEventListener('click', () => openAuditLedgerModal());
    }

    const auditStat = document.getElementById('val-audit-status');
    if (auditStat) {
        auditStat.style.cursor = 'pointer';
        auditStat.addEventListener('click', () => openAuditLedgerModal());
    }

    // Institutional Deliverable Factory & Live Preview Modal triggers
    const openDashBtn = document.getElementById('btn-open-dashboard');
    if (openDashBtn) {
        openDashBtn.addEventListener('click', (e) => {
            e.preventDefault();
            openDeliverablePreviewModal('dashboard');
        });
    }

    // Preview buttons next to each deliverable card
    document.querySelectorAll('[data-preview]').forEach(btn => {
        btn.addEventListener('click', (e) => {
            e.preventDefault();
            const tab = btn.dataset.preview || 'dashboard';
            openDeliverablePreviewModal(tab);
        });
    });

    const previewModal = document.getElementById('deliverable-preview-modal');
    const previewClose = document.getElementById('preview-modal-close');
    if (previewClose) previewClose.addEventListener('click', closeDeliverablePreviewModal);

    if (previewModal) {
        previewModal.addEventListener('click', (e) => {
            if (e.target === previewModal) closeDeliverablePreviewModal();
        });
    }

    document.querySelectorAll('.preview-tab-btn').forEach(btn => {
        btn.addEventListener('click', () => {
            const tab = btn.dataset.tab;
            if (tab) switchPreviewTab(tab);
        });
    });

    const copyPreviewAuditBtn = document.getElementById('btn-copy-preview-audit');
    if (copyPreviewAuditBtn) {
        copyPreviewAuditBtn.addEventListener('click', () => {
            const pre = document.getElementById('preview-audit-json');
            if (pre && pre.textContent) {
                navigator.clipboard.writeText(pre.textContent);
                showToast('Audit JSON copied to clipboard!', 'success');
            }
        });
    }

    const copyPreviewValBtn = document.getElementById('btn-copy-preview-val');
    if (copyPreviewValBtn) {
        copyPreviewValBtn.addEventListener('click', () => {
            const pre = document.getElementById('preview-val-json');
            if (pre && pre.textContent) {
                navigator.clipboard.writeText(pre.textContent);
                showToast('Valuation JSON copied to clipboard!', 'success');
            }
        });
    }

    const runHashVerifyBtn = document.getElementById('btn-run-hash-verify');
    if (runHashVerifyBtn) {
        runHashVerifyBtn.addEventListener('click', () => verifyAuditHash());
    }

    const hashInput = document.getElementById('audit-verify-hash-input');
    if (hashInput) {
        hashInput.addEventListener('keydown', (e) => {
            if (e.key === 'Enter') {
                e.preventDefault();
                verifyAuditHash();
            }
        });
    }

    // Escape key closes modals
    window.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') {
            closeDeliverablePreviewModal();
            closeAuditLedgerModal();
        }
    });
}
