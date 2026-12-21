/**
 * Glyph - Dangerous Function Scanner JavaScript
 * Handles scanning binaries for dangerous/insecure functions
 * and displaying results with severity indicators and usage context.
 *
 * The shared scan machinery (common DOM elements, shared state, target
 * loading, sorting, pagination, stored results, and scan execution) lives in
 * `scan_shared.js`, which must be loaded before this file. This file keeps the
 * dangerous-functions-specific behavior: the LLM analysis and taint analysis
 * features, plus the `scanConfig` object that wires the shared engine to those
 * page-specific hooks.
 */
'use strict';

// ── Page-specific DOM Elements ────────────────────────────────
// (The shared banner/view/delete and results elements live in scan_shared.js.)

// Stored scan results banner: the "Clear LLM Results" button.
const clearStoredBtn = document.getElementById('clear-stored-btn');

// LLM analysis elements
const llmCheckBtn = document.getElementById('llm-check-btn');
const llmModal = document.getElementById('llm-modal');
const llmModalCloseBtn = document.getElementById('llm-modal-close-btn');
const llmModalRetryBtn = document.getElementById('llm-modal-retry-btn');

// Taint analysis elements (context modal button + taint modal)
const taintAnalyzeBtn = document.getElementById('taint-analyze-btn');
// "Run Taint Analysis" batch button (scan results page)
const taintAllBtn = document.getElementById('taint-all-btn');
const taintModal = document.getElementById('taint-modal');
const taintModalCloseBtn = document.getElementById('taint-modal-close-btn');
const taintModalFunctionName = document.getElementById('taint-modal-function-name');
const taintModalSink = document.getElementById('taint-modal-sink');
const taintModalBinary = document.getElementById('taint-modal-binary');
const taintModalTaintedCount = document.getElementById('taint-modal-tainted-count');
const taintModalErrorSection = document.getElementById('taint-modal-error-section');
const taintModalErrorMessage = document.getElementById('taint-modal-error-message');
const taintRiskSection = document.getElementById('taint-risk-section');
const taintEntryPoints = document.getElementById('taint-entry-points');
const taintInputReceivers = document.getElementById('taint-input-receivers');
const taintCallersSection = document.getElementById('taint-callers-section');
const taintCallersBody = document.getElementById('taint-callers-body');
const taintPathsSection = document.getElementById('taint-paths-section');
const taintPathsList = document.getElementById('taint-paths');

// ── Page-specific State ───────────────────────────────────────
// (The shared scan state lives in scan_shared.js.)

// Per-row LLM results keyed by row index:
// {status, analysis, error, model, source: 'stored'|'fresh', modifiedAt?, elapsedMs?}
var llmResults = {};
// Row indices whose LLM analysis is currently in flight (spinner shown in the LLM cell)
var llmPendingIndices = new Set();
// Row index currently open in the LLM modal
var llmModalOpenIndex = null;
// Taint analysis results keyed by the original row index, so results stay
// attached to their finding after column sorting (same pattern as llmResults).
var taintResults = {};
// Row indices whose taint analysis is currently in flight
var taintPendingIndices = new Set();
// True while the batch taint analysis request is in flight
var taintBatchInProgress = false;
// Row index currently open in the taint modal
var taintModalOpenIndex = null;
// Original row index currently open in the context modal (drives the
// per-finding "Run Taint Analysis" button).
var contextModalOpenIndex = null;
// True when the current target has stored LLM analysis results in the DB.
var hasStoredLlmResults = false;

// ── Shared Engine Configuration ───────────────────────────────
// Wires the shared scan engine (scan_shared.js) to the page-specific LLM and
// taint behavior. Every referenced function is a hoisted declaration below,
// and the shared `var` state (lastScanData, ...) is available from
// scan_shared.js.
scanConfig.availableModelsEndpoint = '/api/v1/dangerous-functions/available-models';
scanConfig.scanEndpoint = '/api/v1/dangerous-functions/scan';
scanConfig.scanResultsEndpoint = '/api/v1/dangerous-functions/scan-results';
scanConfig.paginationStorageKey = 'glyph_scan_results_page_size';
scanConfig.createResultRow = createResultRow;
scanConfig.getSortValue = getSortValue;
scanConfig.afterRenderTable = function () {
    renderLlmBadges();
    renderTaintBadges();
};
scanConfig.afterTargetDropdown = function () {
    updateLlmButtonState();
    updateViewStoredButtonState();
    updateTaintAllButtonState();
};
scanConfig.afterScanButtonState = function () {
    updateLlmButtonState();
    updateTaintAllButtonState();
};
scanConfig.beforeScan = function () {
    resetLlmState();
    resetTaintState();
};
scanConfig.onDisplayResults = function (data) {
    // New scan: reset LLM and taint state (stored results are re-fetched below)
    llmResults = {};
    llmPendingIndices.clear();
    llmModalOpenIndex = null;
    taintResults = {};
    taintPendingIndices.clear();
    taintModalOpenIndex = null;
    // A fresh scan resets stored taint results; a restored stored report
    // carries its previously stored taint results for pre-population.
    const results = data.results || [];
    const storedTaint = Array.isArray(data.taint_results) ? data.taint_results : [];
    storedTaint.forEach((entry) => {
        const index = results.findIndex(
            (r) =>
                r.function_name === entry.function_name &&
                r.containing_function === entry.containing_function
        );
        if (index === -1) return;
        taintResults[index] = {
            status: entry.status === 'success' ? 'success' : 'error',
            report: entry,
            user_impacted: entry.user_impacted === true,
            source: 'stored',
        };
    });
};
scanConfig.afterNoResults = function () {
    updateLlmButtonState();
    updateTaintAllButtonState();
};
scanConfig.afterDisplayResults = function (data) {
    updateLlmButtonState();
    updateTaintAllButtonState();
    // Pre-populate badges from stored LLM results for this target (non-blocking)
    loadStoredLlmResults(data.model_name);
};
scanConfig.onStoredResults = function (name) {
    // Decide whether "Clear LLM Results" is actionable for this target.
    return refreshStoredLlmFlag(name);
};
scanConfig.onDeleteStored = function (name) {
    // The scan report and LLM results are gone, so reset the in-memory state
    // and clear the results display for this target.
    if (lastScanData && lastScanData.model_name === name) {
        lastScanData = null;
        llmResults = {};
        llmModalOpenIndex = null;
        hideResults();
        updateLlmButtonState();
        resetTaintState();
        updateTaintAllButtonState();
    }
    hasStoredLlmResults = false;
    updateClearLlmButtonState();
};
scanConfig.onCloseModal = function () {
    contextModalOpenIndex = null;
    updateTaintButtonState();
};
scanConfig.setupExtraListeners = function () {
    if (llmCheckBtn) {
        llmCheckBtn.addEventListener('click', runLLMAnalysis);
    }
    if (llmModalCloseBtn) {
        llmModalCloseBtn.addEventListener('click', closeLlmModal);
    }
    // Close LLM modal on background click
    if (llmModal) {
        llmModal.addEventListener('click', (e) => {
            if (e.target === llmModal) {
                closeLlmModal();
            }
        });
    }
    if (llmModalRetryBtn) {
        llmModalRetryBtn.addEventListener('click', () => {
            if (llmModalOpenIndex !== null) {
                retryLlmFinding(llmModalOpenIndex);
            }
        });
    }
    // Run Taint Analysis (per-finding action from the context modal)
    if (taintAnalyzeBtn) {
        taintAnalyzeBtn.addEventListener('click', () => {
            if (contextModalOpenIndex !== null) {
                runTaintAnalysis(contextModalOpenIndex);
            }
        });
    }
    // Run Taint Analysis (batch action from the scan results page)
    if (taintAllBtn) {
        taintAllBtn.addEventListener('click', runTaintAnalysisAll);
    }
    if (taintModalCloseBtn) {
        taintModalCloseBtn.addEventListener('click', closeTaintModal);
    }
    // Close taint modal on background click
    if (taintModal) {
        taintModal.addEventListener('click', (e) => {
            if (e.target === taintModal) {
                closeTaintModal();
            }
        });
    }
    if (clearStoredBtn) {
        clearStoredBtn.addEventListener('click', clearStoredResults);
    }
};
scanConfig.onEscapeKey = function () {
    if (llmModal && !llmModal.classList.contains('is-hidden')) {
        closeLlmModal();
    }
    if (taintModal && !taintModal.classList.contains('is-hidden')) {
        closeTaintModal();
    }
};

// ── Column Sorting (page-specific ranks) ──────────────────────

/**
 * LLM status rank used when sorting by the LLM column.
 *
 * Findings the LLM judged vulnerable sort first, then safe findings, then
 * analyzed findings without a parseable verdict, then errors, then pending
 * (in-flight) findings, then unanalyzed placeholders.
 * @param {number} originalIndex - Original finding index.
 * @returns {number}
 */
function llmRank(originalIndex) {
    const entry = llmResults[originalIndex];
    if (entry) {
        if (entry.status === 'success') {
            if (entry.is_vulnerability === true) return 0;   // vulnerable
            if (entry.is_vulnerability === false) return 1;  // not vulnerable
            return 2;                                       // analyzed, no verdict
        }
        return 3; // error
    }
    if (llmPendingIndices.has(originalIndex)) return 4;
    return 5;
}

/**
 * Taint status rank used when sorting by the Taint column.
 *
 * Findings whose sink is reachable from user input sort first, then analyzed
 * findings whose sink is not user-reachable, then in-flight (pending)
 * findings, then unanalyzed placeholders.
 * @param {number} originalIndex - Original finding index.
 * @returns {number}
 */
function taintRank(originalIndex) {
    const entry = taintResults[originalIndex];
    if (entry) {
        if (entry.status === 'success') {
            return entry.user_impacted ? 0 : 1;
        }
        return 2; // error
    }
    if (taintPendingIndices.has(originalIndex)) return 3;
    return 4;
}

/**
 * Extract the sort key value for a finding.
 * @param {string} key - Column key from the header's data-sort attribute.
 * @param {Object} finding - Scan result object.
 * @param {number} originalIndex - Original finding index.
 * @returns {string|number}
 */
function getSortValue(key, finding, originalIndex) {
    switch (key) {
        case 'function_name':
            return String(finding.function_name || '').toLowerCase();
        case 'containing_function':
            return String(finding.containing_function || '').toLowerCase();
        case 'severity':
            return severityRank(finding.severity);
        case 'taint':
            return taintRank(originalIndex);
        case 'llm':
            return llmRank(originalIndex);
        default:
            return String(finding[key] || '').toLowerCase();
    }
}

// ── Results Table Rows ────────────────────────────────────────

/**
 * Create a table row for a scan result.
 * @param {Object} result - Scan result object.
 * @param {number} index - Row index for data attribute.
 * @returns {HTMLTableRowElement}
 */
function createResultRow(result, index) {
    const row = document.createElement('tr');
    row.setAttribute('data-index', index);
    row.classList.add('hover-row', 'clickable-row');

    const severityClass = result.severity.toLowerCase();
    const entrypoint = result.entrypoint ? '0x' + result.entrypoint : 'N/A';

    row.innerHTML = `
        <td>${window.Glyph.common.escapeHtml(result.function_name)}</td>
        <td>${window.Glyph.common.escapeHtml(result.containing_function)}</td>
        <td><span class="severity-badge ${severityClass}">${window.Glyph.common.escapeHtml(result.severity)}</span></td>
        <td class="taint-cell"><span class="taint-status-text taint-status-placeholder">&ndash;</span></td>
        <td class="llm-cell"><span class="llm-verdict-text llm-verdict-placeholder">&ndash;</span></td>
    `;

    // Make entire row clickable
    row.addEventListener('click', () => {
        contextModalOpenIndex = index;
        openContextModal(result);
        updateTaintButtonState();
    });

    return row;
}

/**
 * Open the usage context modal with result details.
 * @param {Object} result - Scan result object.
 */
function openContextModal(result) {
    const modalFunctionName = document.getElementById('modal-function-name');
    const modalContainingFunction = document.getElementById('modal-containing-function');
    const modalSeverity = document.getElementById('modal-severity');
    const modalCwe = document.getElementById('modal-cwe');
    const modalDescription = document.getElementById('modal-description');
    const modalSafeAlternative = document.getElementById('modal-safe-alternative');
    const modalUsageContext = document.getElementById('modal-usage-context');
    const containingCodeSection = document.getElementById('containing-code-section');
    const modalContainingCode = document.getElementById('modal-containing-code');

    if (modalFunctionName) modalFunctionName.textContent = result.function_name;
    if (modalContainingFunction) modalContainingFunction.textContent = result.containing_function;

    // Severity with colored badge
    if (modalSeverity) {
        const severityClass = (result.severity || '').toLowerCase();
        modalSeverity.innerHTML = `<span class="severity-badge ${severityClass}">${window.Glyph.common.escapeHtml(result.severity)}</span>`;
    }

    if (modalCwe) modalCwe.textContent = result.cwe;
    if (modalDescription) modalDescription.textContent = result.description;
    if (modalSafeAlternative) modalSafeAlternative.textContent = result.safe_alternative;

    if (modalUsageContext) {
        const contextLines = result.usage_context || [];
        if (contextLines.length > 0) {
            modalUsageContext.textContent = contextLines.join('\n');
        } else {
            modalUsageContext.textContent = '(No usage context available)';
        }
    }

    // Show containing function code if available
    if (containingCodeSection && modalContainingCode) {
        const code = result.containing_function_code || '';
        if (code) {
            modalContainingCode.textContent = code;
            containingCodeSection.classList.remove('is-hidden');
        } else {
            containingCodeSection.classList.add('is-hidden');
        }
    }

    if (contextModal) {
        contextModal.classList.remove('is-hidden');
    }
}

// ── Stored LLM Results ────────────────────────────────────────

/**
 * Clear the stored LLM analysis results for the current target.
 *
 * Only the LLM results are removed; the stored scan report stays in place,
 * so the banner is re-checked instead of being hidden outright.
 */
async function clearStoredResults() {
    const targetName = getCurrentTargetName();
    if (!targetName || !clearStoredBtn) return;

    const btnText = clearStoredBtn.querySelector('.btn-text');
    const btnLoading = clearStoredBtn.querySelector('.btn-loading');
    clearStoredBtn.disabled = true;
    if (btnText) btnText.classList.add('is-hidden');
    if (btnLoading) btnLoading.classList.remove('is-hidden');

    try {
        const response = await fetch(
            `/api/v1/dangerous-functions/llm-results?target_name=${encodeURIComponent(targetName)}`,
            { method: 'DELETE' }
        );
        if (!response.ok) {
            throw new Error(`HTTP ${response.status}`);
        }
        // Drop the stored LLM results from memory and reset the row badges.
        if (lastScanData && lastScanData.model_name === targetName) {
            llmResults = {};
            renderLlmBadges();
            updateLlmButtonState();
        }
        // The LLM results are gone; the scan report remains, so keep the
        // banner but disable Clear until new LLM results exist.
        hasStoredLlmResults = false;
        updateClearLlmButtonState();
        // The scan report is untouched, so re-check the banner state.
        checkStoredResults();
    } catch (error) {
        console.error('Failed to clear stored LLM results:', error);
        showScanError('Failed to clear stored LLM results. Please try again.');
    } finally {
        // Re-derive the button state: disabled once the results are gone,
        // re-enabled if the clear request failed and results still exist.
        updateClearLlmButtonState();
        if (btnText) btnText.classList.remove('is-hidden');
        if (btnLoading) btnLoading.classList.add('is-hidden');
    }
}

/**
 * Refresh whether the current target has stored LLM results and update the
 * "Clear LLM Results" button state accordingly.
 * @param {string} targetName - The target to check.
 */
async function refreshStoredLlmFlag(targetName) {
    try {
        const response = await fetch(
            `/api/v1/dangerous-functions/llm-results?target_name=${encodeURIComponent(targetName)}`
        );
        if (!response.ok) return;
        const result = await response.json();
        const count = (result.data && result.data.count) || 0;
        if (getCurrentTargetName() === targetName) {
            hasStoredLlmResults = count > 0;
            updateClearLlmButtonState();
        }
    } catch (error) {
        console.warn('Failed to check stored LLM results:', error);
    }
}

/**
 * True when the current target has LLM analysis results available to clear,
 * either stored in the database or freshly loaded in memory after an LLM
 * analysis run (e.g., right after a scan's findings are analyzed).
 * @returns {boolean} Whether there are LLM results to clear.
 */
function hasLlmResultsToClear() {
    if (hasStoredLlmResults) return true;
    return isCurrentTargetResultsLoaded() && Object.keys(llmResults).length > 0;
}

/**
 * Enable the "Clear LLM Results" button whenever the current target has LLM
 * analysis results to clear — stored in the database or freshly loaded in
 * memory after a scan's findings are analyzed.
 */
function updateClearLlmButtonState() {
    if (!clearStoredBtn) return;
    clearStoredBtn.disabled = !hasLlmResultsToClear();
}

// ── LLM Analysis ──────────────────────────────────────────────

/**
 * Reset LLM state at the start of a new scan.
 */
function resetLlmState() {
    lastScanData = null;
    llmResults = {};
    llmPendingIndices.clear();
    llmModalOpenIndex = null;
    updateLlmButtonState();
}

/**
 * True when LLM analysis results are already available for the findings
 * currently displayed for the selected target (in memory, whether stored or
 * freshly analyzed). Only successful analyses count as available results;
 * failed analyses leave the button enabled so the run can be retried.
 * @returns {boolean} Whether LLM results are available for the current target.
 */
function hasLlmResultsForCurrentTarget() {
    if (!isCurrentTargetResultsLoaded()) return false;
    return Object.values(llmResults).some((entry) => entry && entry.status === 'success');
}

/**
 * Enable the "Check with LLM" button when a target is selected or the last
 * scan produced findings for that target — unless LLM results are already
 * available for the current target, in which case the button is disabled.
 * Clicking it runs a scan first when no results are available yet for the
 * selected target.
 */
function updateLlmButtonState() {
    if (!llmCheckBtn) return;
    const hasTarget = !!(targetSelect && targetSelect.value);
    llmCheckBtn.disabled =
        scanInProgress ||
        hasLlmResultsForCurrentTarget() ||
        !(hasFindingsForCurrentTarget() || hasTarget);
}

/**
 * Set the LLM button loading state (reuses the btn-text/btn-loading swap pattern).
 * @param {boolean} loading - Whether LLM analysis is in progress.
 */
function setLlmLoading(loading) {
    if (!llmCheckBtn) return;

    const btnText = llmCheckBtn.querySelector('.btn-text');
    const btnLoading = llmCheckBtn.querySelector('.btn-loading');

    if (btnText) btnText.classList.toggle('is-hidden', loading);
    if (btnLoading) btnLoading.classList.toggle('is-hidden', !loading);

    if (loading) {
        llmCheckBtn.disabled = true;
    } else {
        updateLlmButtonState();
    }
}

/**
 * Format an ISO timestamp as "YYYY-MM-DD HH:MM UTC" for tooltips/labels.
 * @param {string|undefined} iso - ISO 8601 timestamp.
 * @returns {string}
 */
function formatUtcTimestamp(iso) {
    if (!iso) return 'unknown time';
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return String(iso);
    const pad = (n) => String(n).padStart(2, '0');
    return (
        `${date.getUTCFullYear()}-${pad(date.getUTCMonth() + 1)}-${pad(date.getUTCDate())} ` +
        `${pad(date.getUTCHours())}:${pad(date.getUTCMinutes())} UTC`
    );
}

/**
 * Fetch stored LLM results for a target and fill matching row badges.
 * Non-fatal: on failure the placeholder badges stay in place.
 * @param {string} targetName - The scanned target name (persistence key).
 */
async function loadStoredLlmResults(targetName) {
    if (!targetName) return;
    const expectedScan = lastScanData;

    try {
        const response = await fetch(
            `/api/v1/dangerous-functions/llm-results?target_name=${encodeURIComponent(targetName)}`
        );
        if (!response.ok) return;

        const result = await response.json();
        const storedResults = (result.data && result.data.results) || [];

        // Bail out if a newer scan has replaced the current one while fetching
        if (expectedScan !== lastScanData) return;

        storedResults.forEach((entry) => {
            const index = (expectedScan.results || []).findIndex(
                (r) =>
                    r.function_name === entry.function_name &&
                    r.containing_function === entry.containing_function &&
                    String(r.entrypoint ?? '') === String(entry.entrypoint ?? '')
            );
            if (index === -1) return;

            llmResults[index] = {
                status: entry.status,
                analysis: entry.analysis || '',
                error: entry.error || '',
                model: entry.model_name || '',
                source: 'stored',
                modifiedAt: entry.modified_at,
                elapsedMs: entry.elapsed_ms,
                is_vulnerability: entry.is_vulnerability ?? null,
                confidence: entry.confidence || '',
                verdict: entry.verdict || '',
            };
        });

        renderLlmBadges();
        // Stored results just appeared for the on-screen target, so the
        // "Clear LLM Results" button must reflect that dynamically.
        updateClearLlmButtonState();
        // LLM results are now available for the current target, so the
        // "Check with LLM" button must be disabled dynamically.
        updateLlmButtonState();
    } catch (error) {
        console.warn('Failed to load stored LLM results:', error);
    }
}

/**
 * Render the LLM verdict button in each results row based on llmResults.
 */
function renderLlmBadges() {
    if (!scanResultsBody) return;

    scanResultsBody.querySelectorAll('tr[data-index]').forEach((row) => {
        const index = Number(row.getAttribute('data-index'));
        const cell = row.querySelector('.llm-cell');
        if (!cell) return;

        const entry = llmResults[index];
        if (!entry) {
            if (llmPendingIndices.has(index)) {
                // Analysis for this finding is in flight: show a spinner so
                // the user can see the row is being processed.
                cell.innerHTML =
                    '<span class="llm-verdict-text llm-verdict-pending" role="status" aria-label="LLM analysis in progress">' +
                    '<span class="llm-spinner" aria-hidden="true"></span>Analyzing&hellip;</span>';
            } else {
                cell.innerHTML = '<span class="llm-verdict-text llm-verdict-placeholder">&ndash;</span>';
            }
            return;
        }

        const isSuccess = entry.status === 'success';
        const finding =
            lastScanData && Array.isArray(lastScanData.results) ? lastScanData.results[index] : null;
        const findingName = finding && finding.function_name ? finding.function_name : '';

        // The LLM cell shows a single button summarizing the verdict
        // (finding + confidence) or the analysis status. Clicking it opens the
        // LLM analysis modal.
        let btnClass;
        let btnText;
        if (!isSuccess) {
            btnClass = 'llm-verdict-error';
            btnText = 'Error';
        } else if (entry.is_vulnerability === true) {
            btnClass = 'llm-verdict-vulnerable';
            btnText = entry.confidence ? `Vulnerable (${entry.confidence})` : 'Vulnerable';
        } else if (entry.is_vulnerability === false) {
            btnClass = 'llm-verdict-safe';
            btnText = entry.confidence ? `Safe (${entry.confidence})` : 'Safe';
        } else if (entry.verdict === 'UNCERTAIN') {
            btnClass = 'llm-verdict-uncertain';
            btnText = entry.confidence ? `Uncertain (${entry.confidence})` : 'Uncertain';
        } else {
            btnClass = 'llm-verdict-success';
            btnText = 'Analyzed';
        }

        const verdict = document.createElement('button');
        verdict.type = 'button';
        verdict.className = `llm-verdict-text ${btnClass}`;
        verdict.textContent = btnText;
        verdict.title =
            entry.source === 'stored'
                ? `Stored ${formatUtcTimestamp(entry.modifiedAt)}`
                : 'New - just analyzed';
        verdict.setAttribute('aria-label', isSuccess
            ? `View LLM analysis for ${findingName}: ${btnText}`
            : `View LLM analysis error for ${findingName}`);
        verdict.addEventListener('click', (e) => {
            e.stopPropagation();
            openLlmModal(index);
        });

        cell.innerHTML = '';
        cell.appendChild(verdict);
    });
}

/**
 * Render the Taint column badges for all result rows.
 *
 * Each cell shows:
 *  - a spinner while taint analysis is in flight,
 *  - a placeholder "–" when no analysis has been run,
 *  - an "Error" badge on failure,
 *  - a short status badge on success ("User-reachable" when the sink is
 *    reachable from user input, "Not reachable" otherwise).
 *
 * Clicking a badge opens the taint analysis modal for that row.
 */
function renderTaintBadges() {
    if (!scanResultsBody) return;

    scanResultsBody.querySelectorAll('tr[data-index]').forEach((row) => {
        const index = Number(row.getAttribute('data-index'));
        const cell = row.querySelector('.taint-cell');
        if (!cell) return;

        const entry = taintResults[index];
        if (!entry) {
            if (taintPendingIndices.has(index)) {
                // Analysis for this finding is in flight: show a spinner so
                // the user can see the row is being processed.
                cell.innerHTML =
                    '<span class="taint-status-text taint-status-pending" role="status" aria-label="Taint analysis in progress">' +
                    '<span class="taint-spinner" aria-hidden="true"></span>Analyzing&hellip;</span>';
            } else {
                cell.innerHTML = '<span class="taint-status-text taint-status-placeholder">&ndash;</span>';
            }
            return;
        }

        const finding =
            lastScanData && Array.isArray(lastScanData.results) ? lastScanData.results[index] : null;
        const findingName = finding && finding.function_name ? finding.function_name : '';

        if (entry.status !== 'success') {
            const btn = document.createElement('button');
            btn.type = 'button';
            btn.className = 'taint-status-text taint-status-error';
            btn.textContent = 'Error';
            btn.title =
                entry.error || (entry.report && entry.report.error) || 'Taint analysis failed';
            btn.setAttribute('aria-label', `View taint analysis error for ${findingName}`);
            btn.addEventListener('click', (e) => {
                e.stopPropagation();
                openTaintModal(index);
            });
            cell.innerHTML = '';
            cell.appendChild(btn);
            return;
        }

        const impacted = entry.user_impacted === true;

        const badge = document.createElement('button');
        badge.type = 'button';
        badge.className = impacted
            ? 'taint-status-text taint-status-impacted'
            : 'taint-status-text taint-status-safe';
        badge.textContent = impacted ? 'User-reachable' : 'Not reachable';
        badge.title = impacted
            ? 'Taint analysis found user input can reach this sink'
            : 'Taint analysis found no user input reaching this sink';
        badge.setAttribute(
            'aria-label',
            impacted
                ? `User input can reach the sink of ${findingName}. View taint analysis`
                : `User input cannot reach the sink of ${findingName}. View taint analysis`
        );
        badge.addEventListener('click', (e) => {
            e.stopPropagation();
            openTaintModal(index);
        });
        cell.innerHTML = '';
        cell.appendChild(badge);
    });
}

/**
 * Error thrown when the LLM analysis request fails before the result stream
 * begins. `code` is 'LLM_NOT_CONFIGURED' for 503 responses.
 */
class LlmAnalysisRequestError extends Error {
    constructor(message, code = 'REQUEST_FAILED') {
        super(message);
        this.name = 'LlmAnalysisRequestError';
        this.code = code;
    }
}

/**
 * POST findings to the LLM analysis endpoint and consume the Server-Sent
 * Events response, invoking onResult(index, entry) as each finding's analysis
 * completes and onDone(summary) when the stream ends.
 *
 * @param {object} scanData - The scan data (provides model_name).
 * @param {Array} findings - Findings to send.
 * @param {function} onResult - Called per finding with (index, entry).
 * @param {function} onDone - Called once with the summary object.
 * @throws {LlmAnalysisRequestError} On any non-2xx response before streaming
 *   starts (e.g. 503 LLM_NOT_CONFIGURED / LLM_ENDPOINT_BLOCKED), or when the
 *   SSE stream ends without a `done` event (server closed the stream early).
 */
async function streamLlmAnalysis(scanData, findings, onResult, onDone) {
    const response = await fetch('/api/v1/dangerous-functions/llm-analysis', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            target_name: scanData.model_name,
            save: true,
            findings: findings,
        }),
    });

    if (!response.ok) {
        // The server answered with a proper error body (e.g. 503
        // LLM_NOT_CONFIGURED or LLM_ENDPOINT_BLOCKED). Surface the
        // machine-readable code and the human-readable message so the caller
        // can show a specific banner.
        const errorData = await response.json().catch(() => ({}));
        const detail = (errorData && errorData.detail) || {};
        const error = detail.error || {};
        const code = error.code || (response.status === 503 ? 'LLM_NOT_CONFIGURED' : 'REQUEST_FAILED');
        const message =
            error.message ||
            (response.status === 503
                ? 'LLM analysis is not configured or disabled.'
                : `LLM analysis failed (${response.status})`);
        throw new LlmAnalysisRequestError(message, code);
    }

    const contentType = response.headers.get('content-type') || '';
    if (!contentType.includes('text/event-stream')) {
        // Fallback: the server answered with a plain JSON body (older API).
        const result = await response.json();
        const data = result.data || {};
        const resultsMap = data.results || {};
        findings.forEach((_, index) => {
            const entry = resultsMap[String(index)];
            if (entry) onResult(index, entry);
        });
        onDone(data);
        return;
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    let doneReceived = false;

    while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });

        // SSE events are separated by a blank line
        let separator;
        while ((separator = buffer.indexOf('\n\n')) !== -1) {
            const rawEvent = buffer.slice(0, separator);
            buffer = buffer.slice(separator + 2);

            let eventType = 'message';
            const dataLines = [];
            for (const line of rawEvent.split('\n')) {
                if (line.startsWith('event:')) {
                    eventType = line.slice(6).trim();
                } else if (line.startsWith('data:')) {
                    dataLines.push(line.slice(5).trim());
                }
            }
            if (dataLines.length === 0) continue;

            let data;
            try {
                data = JSON.parse(dataLines.join('\n'));
            } catch (parseError) {
                console.error('Failed to parse LLM stream event:', parseError);
                continue;
            }

            if (eventType === 'result') {
                onResult(data.index, data);
            } else if (eventType === 'done') {
                onDone(data);
                doneReceived = true;
            }
        }
    }

    if (!doneReceived) {
        // The stream ended without a `done` event: the server closed the
        // connection before the analysis completed (e.g. the request failed
        // mid-stream). Surface it as an error instead of silently doing nothing.
        throw new LlmAnalysisRequestError(
            'LLM analysis ended unexpectedly without a completion event. Please try again.',
            'STREAM_INCOMPLETE'
        );
    }
}

/**
 * Send all findings from the last scan to the LLM analysis endpoint.
 * When no scan has been run yet for the currently selected target, a scan is
 * performed first so the user can go straight from target selection to LLM
 * analysis.
 */
async function runLLMAnalysis() {
    // No scan results for the selected target yet: run a scan first
    if (!hasFindingsForCurrentTarget()) {
        if (!targetSelect || !targetSelect.value || scanInProgress) return;

        setLlmLoading(true);
        hideError();
        scanInProgress = true;
        resetLlmState();

        try {
            const { data, targetName } = await performScan();
            displayResults(data, targetName);
        } catch (error) {
            console.error('Scan failed:', error);
            showScanError(error.message || 'Scan failed. Please try again.');
            setLlmLoading(false);
            return;
        } finally {
            scanInProgress = false;
            updateLlmButtonState();
        }

        // The scan found nothing to analyze
        if (!hasFindingsForCurrentTarget()) {
            showErrorBanner(
                'No dangerous functions were found for this target, so there is nothing to analyze with the LLM.'
            );
            setLlmLoading(false);
            return;
        }
    }

    const scanData = lastScanData;
    const findings = scanData.results;

    setLlmLoading(true);
    hideError();

    // Show a spinner in every LLM cell while the analysis is in flight
    findings.forEach((_, index) => llmPendingIndices.add(index));
    renderLlmBadges();

    try {
        // Results arrive one at a time over the SSE stream; each badge is
        // rendered as soon as its finding's analysis completes.
        await streamLlmAnalysis(
            scanData,
            findings,
            (index, entry) => {
                if (scanData !== lastScanData) return; // a newer scan replaced these results
                llmResults[index] = {
                    status: entry.status,
                    analysis: entry.analysis || '',
                    error: entry.error || '',
                    model: entry.model || '',
                    source: 'fresh',
                    elapsedMs: entry.elapsed_ms,
                    is_vulnerability: entry.is_vulnerability ?? null,
                    confidence: entry.confidence || '',
                    verdict: entry.verdict || '',
                };
                llmPendingIndices.delete(index);
                renderLlmBadges();
                // A result just became available, so the "Clear LLM Results"
                // button must reflect that immediately (not only at stream end).
                updateClearLlmButtonState();
            },
            (summary) => {
                if (scanData !== lastScanData) return; // a newer scan replaced these results

                // Fresh LLM results were just saved for the current target, so
                // the "Clear LLM Results" button must become enabled dynamically.
                updateClearLlmButtonState();

                if (typeof Toast !== 'undefined') {
                    const succeeded = summary.succeeded ?? 0;
                    const total = summary.total ?? findings.length;
                    if (succeeded > 0) {
                        Toast.success(`LLM analysis complete: ${succeeded}/${total} succeeded`);
                    }
                    if (summary.failed > 0) {
                        Toast.error(`${summary.failed} finding(s) failed LLM analysis - click "Error" to view details.`);
                    }
                }
            }
        );
    } catch (error) {
        console.error('LLM analysis failed:', error);
        if (error instanceof LlmAnalysisRequestError && error.code === 'LLM_NOT_CONFIGURED') {
            showErrorBanner(
                'LLM analysis is not configured or disabled. Enable it in Settings (LLM Analysis), then try again.'
            );
        } else if (error instanceof LlmAnalysisRequestError) {
            showErrorBanner(error.message);
        } else {
            showErrorBanner('LLM analysis request failed. Please try again.');
        }
    } finally {
        llmPendingIndices.clear();
        setLlmLoading(false);
        renderLlmBadges();
    }
}

/**
 * Re-analyze a single finding (per-finding retry from the LLM modal).
 * @param {number} index - Row index of the finding to retry.
 */
async function retryLlmFinding(index) {
    if (!lastScanData || !Array.isArray(lastScanData.results)) return;
    const scanData = lastScanData;
    const finding = scanData.results[index];
    if (!finding) return;

    setLlmLoading(true);
    llmPendingIndices.add(index);
    renderLlmBadges();

    try {
        await streamLlmAnalysis(
            scanData,
            [finding],
            (streamIndex, entry) => {
                if (scanData !== lastScanData) return; // a newer scan replaced these results
                llmResults[index] = {
                    status: entry.status,
                    analysis: entry.analysis || '',
                    error: entry.error || '',
                    model: entry.model || '',
                    source: 'fresh',
                    elapsedMs: entry.elapsed_ms,
                    is_vulnerability: entry.is_vulnerability ?? null,
                    confidence: entry.confidence || '',
                    verdict: entry.verdict || '',
                };
                llmPendingIndices.delete(index);
                renderLlmBadges();
                updateClearLlmButtonState();

                // Refresh the modal if it is still open on this row
                if (llmModalOpenIndex === index) {
                    openLlmModal(index);
                }
            },
            () => {
                // Stream finished; nothing further to do for a single retry.
            }
        );
    } catch (error) {
        console.error('LLM retry failed:', error);
        if (error instanceof LlmAnalysisRequestError && error.code === 'LLM_NOT_CONFIGURED') {
            showErrorBanner(
                'LLM analysis is not configured or disabled. Enable it in Settings (LLM Analysis), then try again.'
            );
        } else if (error instanceof LlmAnalysisRequestError) {
            showErrorBanner(error.message);
        } else {
            showErrorBanner('LLM analysis request failed. Please try again.');
        }
    } finally {
        llmPendingIndices.delete(index);
        setLlmLoading(false);
        renderLlmBadges();
    }
}

/**
 * Open the LLM analysis modal for a row.
 * @param {number} index - Row index of the finding.
 */
function openLlmModal(index) {
    if (!llmModal) return;
    const entry = llmResults[index];
    const finding =
        lastScanData && Array.isArray(lastScanData.results) ? lastScanData.results[index] : null;
    if (!entry || !finding) return;

    llmModalOpenIndex = index;

    const elFunctionName = document.getElementById('llm-modal-function-name');
    const elContaining = document.getElementById('llm-modal-containing-function');
    const elSource = document.getElementById('llm-modal-source');
    const elModel = document.getElementById('llm-modal-model');
    const elElapsed = document.getElementById('llm-modal-elapsed');
    const elVerdict = document.getElementById('llm-modal-verdict');
    const errorSection = document.getElementById('llm-modal-error-section');
    const elErrorMessage = document.getElementById('llm-modal-error-message');
    const analysisSection = document.getElementById('llm-modal-analysis-section');
    const elAnalysis = document.getElementById('llm-modal-analysis');

    if (elFunctionName) elFunctionName.textContent = finding.function_name;
    if (elContaining) elContaining.textContent = finding.containing_function;
    if (elSource) {
        elSource.textContent =
            entry.source === 'stored'
                ? `Stored ${formatUtcTimestamp(entry.modifiedAt)}`
                : 'New - just analyzed';
    }
    if (elModel) elModel.textContent = entry.model || 'unknown';
    if (elElapsed) elElapsed.textContent = entry.elapsedMs != null ? `${entry.elapsedMs} ms` : 'N/A';

    // Verdict pill: shown only when the LLM emitted a parseable verdict.
    if (elVerdict) {
        if (entry.status === 'success' && entry.is_vulnerability !== null && entry.is_vulnerability !== undefined) {
            const confidenceLabel = entry.confidence ? ` (${entry.confidence} confidence)` : '';
            elVerdict.textContent = entry.is_vulnerability ? `Vulnerable${confidenceLabel}` : `Not vulnerable${confidenceLabel}`;
            elVerdict.className = `llm-verdict-pill ${entry.is_vulnerability ? 'llm-verdict-vulnerable' : 'llm-verdict-safe'}`;
            elVerdict.classList.remove('is-hidden');
        } else {
            elVerdict.textContent = '';
            elVerdict.className = 'llm-verdict-pill';
            elVerdict.classList.add('is-hidden');
        }
    }

    const isSuccess = entry.status === 'success';
    if (errorSection) errorSection.classList.toggle('is-hidden', isSuccess);
    if (analysisSection) analysisSection.style.display = isSuccess ? '' : 'none';
    if (!isSuccess && elErrorMessage) elErrorMessage.textContent = entry.error || 'Unknown error';
    if (isSuccess && elAnalysis) {
        // Render the LLM analysis as Markdown preview. The renderer escapes
        // all source text, so no raw HTML from the model can execute.
        elAnalysis.innerHTML =
            typeof renderMarkdown === 'function'
                ? renderMarkdown(entry.analysis || '')
                : window.Glyph.common.escapeHtml(entry.analysis || '');
    }

    llmModal.classList.remove('is-hidden');
}

/**
 * Close the LLM analysis modal.
 */
function closeLlmModal() {
    if (llmModal) {
        llmModal.classList.add('is-hidden');
    }
    llmModalOpenIndex = null;
}

// ── Taint Analysis ────────────────────────────────────────────

/**
 * Reset taint analysis state at the start of a new scan.
 */
function resetTaintState() {
    taintResults = {};
    taintPendingIndices.clear();
    taintBatchInProgress = false;
    taintModalOpenIndex = null;
    contextModalOpenIndex = null;
    updateTaintButtonState();
    updateTaintAllButtonState();
}

/**
 * Enable the "Run Taint Analysis" button only when the target type is
 * `binary` and a finding row is open in the context modal. Taint analysis
 * requires a binaryId, which only exists for binary scan targets.
 */
function updateTaintButtonState() {
    if (!taintAnalyzeBtn) return;
    const isBinaryTarget =
        targetTypeSelect && targetTypeSelect.value === 'binary' && targetSelect && targetSelect.value;
    const rowOpen = contextModalOpenIndex !== null;
    const pending = taintPendingIndices.size > 0;
    taintAnalyzeBtn.disabled = !isBinaryTarget || !rowOpen || pending;
    taintAnalyzeBtn.title = isBinaryTarget ? '' : 'Taint analysis requires a binary target';
}

/**
 * Set the taint button loading state (reuses the btn-text/btn-loading swap pattern).
 * @param {boolean} loading - Whether taint analysis is in progress.
 */
function setTaintLoading(loading) {
    if (!taintAnalyzeBtn) return;
    const btnText = taintAnalyzeBtn.querySelector('.btn-text');
    const btnLoading = taintAnalyzeBtn.querySelector('.btn-loading');
    if (btnText) btnText.classList.toggle('is-hidden', loading);
    if (btnLoading) btnLoading.classList.toggle('is-hidden', !loading);
    if (loading) {
        taintAnalyzeBtn.disabled = true;
    } else {
        updateTaintButtonState();
    }
    updateTaintAllButtonState();
}

/**
 * Run taint analysis for a single finding.
 * @param {number} index - Original row index of the finding.
 */
async function runTaintAnalysis(index) {
    if (!lastScanData || !Array.isArray(lastScanData.results)) return;
    const finding = lastScanData.results[index];
    if (!finding) return;

    // Taint analysis requires a binaryId, which only exists for binary targets.
    if (!targetTypeSelect || targetTypeSelect.value !== 'binary' || !targetSelect || !targetSelect.value) {
        updateTaintButtonState();
        return;
    }
    const binaryId = parseInt(targetSelect.value, 10);
    if (Number.isNaN(binaryId)) return;

    taintPendingIndices.add(index);
    setTaintLoading(true);

    try {
        const response = await fetch('/api/v1/dangerous-functions/taint-analysis', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                binaryId,
                function_name: finding.function_name,
                containing_function: finding.containing_function || null,
            }),
        });

        const result = await response.json().catch(() => ({}));

        if (!response.ok) {
            const message =
                (result.error && result.error.message) ||
                (result.detail != null ? String(result.detail) : null) ||
                `Taint analysis failed (${response.status})`;
            taintResults[index] = { status: 'error', error: message };
            openTaintModal(index);
            return;
        }

        taintResults[index] = { status: 'success', report: result.data || {} };
        openTaintModal(index);
    } catch (error) {
        console.error('Taint analysis failed:', error);
        taintResults[index] = {
            status: 'error',
            error: 'Taint analysis request failed. Please try again.',
        };
        openTaintModal(index);
    } finally {
        taintPendingIndices.delete(index);
        setTaintLoading(false);
        renderTaintBadges();
    }
}

/**
 * Update the "Run Taint Analysis" button state.
 *
 * The button is enabled only when a scan has completed for the currently
 * selected target, the target type is `binary` (taint analysis requires a
 * binaryId), and no taint analysis is in flight (single or batch).
 */
function updateTaintAllButtonState() {
    if (!taintAllBtn) return;
    const isBinaryTarget =
        targetTypeSelect && targetTypeSelect.value === 'binary' && targetSelect && targetSelect.value;
    const hasFindings = hasFindingsForCurrentTarget();
    const busy = scanInProgress || taintBatchInProgress || taintPendingIndices.size > 0;
    taintAllBtn.disabled = !isBinaryTarget || !hasFindings || busy;
    taintAllBtn.title = isBinaryTarget ? '' : 'Taint analysis requires a binary target';
}

/**
 * Set the batch taint button loading state (btn-text/btn-loading swap).
 * @param {boolean} loading - Whether the batch taint analysis is in progress.
 */
function setTaintAllLoading(loading) {
    if (!taintAllBtn) return;
    const btnText = taintAllBtn.querySelector('.btn-text');
    const btnLoading = taintAllBtn.querySelector('.btn-loading');
    if (btnText) btnText.classList.toggle('is-hidden', loading);
    if (btnLoading) btnLoading.classList.toggle('is-hidden', !loading);
    if (loading) {
        taintAllBtn.disabled = true;
    } else {
        updateTaintAllButtonState();
    }
}

/**
 * Run taint analysis for all findings of the currently displayed scan in a
 * single batch request. The binary's call graph is built once server-side,
 * so this is far cheaper than running the per-finding analysis repeatedly.
 * Results are stored per row and rendered as checkboxes in the Taint column
 * (checked when the sink is reachable from user input).
 */
async function runTaintAnalysisAll() {
    if (!lastScanData || !Array.isArray(lastScanData.results) || lastScanData.results.length === 0) return;
    if (taintBatchInProgress || taintPendingIndices.size > 0) return;

    if (!targetTypeSelect || targetTypeSelect.value !== 'binary' || !targetSelect || !targetSelect.value) {
        updateTaintAllButtonState();
        return;
    }
    const binaryId = parseInt(targetSelect.value, 10);
    if (Number.isNaN(binaryId)) return;

    const results = lastScanData.results;
    taintBatchInProgress = true;
    setTaintAllLoading(true);
    taintPendingIndices = new Set(results.map((_, i) => i));
    renderTaintBadges();

    try {
        const response = await fetch('/api/v1/dangerous-functions/taint-analysis/batch', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                binaryId,
                findings: results.map((r) => ({
                    function_name: r.function_name,
                    containing_function: r.containing_function || null,
                })),
            }),
        });

        const result = await response.json().catch(() => ({}));

        if (!response.ok) {
            const message =
                (result.error && result.error.message) ||
                (result.detail != null ? String(result.detail) : null) ||
                `Batch taint analysis failed (${response.status})`;
            Toast.error(message);
            return;
        }

        const data = result.data || {};
        const findings = Array.isArray(data.findings) ? data.findings : [];
        findings.forEach((entry, i) => {
            const index = results.findIndex(
                (r) =>
                    r.function_name === entry.function_name &&
                    r.containing_function === entry.containing_function
            );
            if (index === -1) return;
            taintResults[index] = {
                status: entry.status === 'success' ? 'success' : 'error',
                report: entry,
                user_impacted: entry.user_impacted === true,
                source: 'fresh',
            };
        });

        const summary = data.summary || {};
        if (summary.user_impacted_count > 0) {
            Toast.success(
                `Taint analysis complete: ${summary.user_impacted_count} sink(s) reachable from user input`
            );
        } else if (summary.succeeded > 0) {
            Toast.success('Taint analysis complete: no sinks reachable from user input');
        }
        if (summary.failed > 0) {
            Toast.error(`${summary.failed} finding(s) could not be analyzed`);
        }
    } catch (error) {
        console.error('Batch taint analysis failed:', error);
        Toast.error('Batch taint analysis request failed. Please try again.');
    } finally {
        taintBatchInProgress = false;
        taintPendingIndices.clear();
        setTaintAllLoading(false);
        renderTaintBadges();
    }
}

/**
 * Open the taint analysis modal for a row.
 * @param {number} index - Original row index of the finding.
 */
function openTaintModal(index) {
    if (!taintModal) return;
    const entry = taintResults[index];
    const finding =
        lastScanData && Array.isArray(lastScanData.results) ? lastScanData.results[index] : null;
    if (!entry || !finding) return;

    taintModalOpenIndex = index;
    const report = entry.status === 'success' ? entry.report || {} : null;

    if (taintModalFunctionName) taintModalFunctionName.textContent = finding.function_name;
    if (taintModalSink) {
        taintModalSink.textContent = report ? (report.sink_function || finding.containing_function) : finding.containing_function;
    }
    if (taintModalBinary) {
        const binary = report
            ? availableBinaries.find((b) => String(b.id) === String(report.binary_id))
            : null;
        taintModalBinary.textContent = binary
            ? binary.name
            : report
              ? `Binary ${report.binary_id}`
              : 'N/A';
    }
    if (taintModalTaintedCount) {
        taintModalTaintedCount.textContent = report ? (report.total_tainted_callers ?? 0) : '0';
    }

    const isSuccess = entry.status === 'success';
    if (taintModalErrorSection) taintModalErrorSection.classList.toggle('is-hidden', isSuccess);
    if (!isSuccess && taintModalErrorMessage) {
        taintModalErrorMessage.textContent =
            entry.error || (entry.report && entry.report.error) || 'Unknown error';
    }
    if (taintRiskSection) taintRiskSection.classList.toggle('is-hidden', !isSuccess);
    if (taintCallersSection) taintCallersSection.classList.toggle('is-hidden', !isSuccess);

    if (isSuccess) {
        renderTaintReport(report || {});
    }

    taintModal.classList.remove('is-hidden');
}

/**
 * Render the taint report sections (entry points, input receivers, callers
 * table, and taint paths) from a successful taint report.
 * @param {Object} report - Taint report object from the API.
 */
function renderTaintReport(report) {
    if (taintEntryPoints) {
        const eps = report.entry_points_reaching_sink || [];
        taintEntryPoints.textContent = eps.length ? eps.join(', ') : 'None';
    }
    if (taintInputReceivers) {
        const irs = report.input_receivers_reaching_sink || [];
        taintInputReceivers.textContent = irs.length ? irs.join(', ') : 'None';
    }

    if (taintCallersBody) {
        taintCallersBody.innerHTML = '';
        const callers = report.tainted_callers || [];
        if (callers.length === 0) {
            const tr = document.createElement('tr');
            const td = document.createElement('td');
            td.colSpan = 4;
            td.textContent = 'No functions can reach the sink.';
            tr.appendChild(td);
            taintCallersBody.appendChild(tr);
        } else {
            callers.forEach((c) => {
                const tr = document.createElement('tr');
                const ep = c.entrypoint ? String(c.entrypoint) : 'N/A';
                const flags = [];
                if (c.is_entry_point) flags.push('entry');
                if (c.is_input_receiver) flags.push('input');
                tr.innerHTML = `
                    <td>${window.Glyph.common.escapeHtml(c.function_name)}</td>
                    <td>${window.Glyph.common.escapeHtml(ep)}</td>
                    <td>${window.Glyph.common.escapeHtml(String(c.depth))}</td>
                    <td>${window.Glyph.common.escapeHtml(flags.join(', ') || '—')}</td>
                `;
                taintCallersBody.appendChild(tr);
            });
        }
    }

    if (taintPathsSection && taintPathsList) {
        const paths = report.paths || [];
        if (paths.length === 0) {
            taintPathsSection.classList.add('is-hidden');
        } else {
            taintPathsSection.classList.remove('is-hidden');
            taintPathsList.innerHTML = '';
            paths.forEach((path) => {
                const li = document.createElement('li');
                li.className = 'taint-path';
                li.textContent = path.join('  →  ');
                taintPathsList.appendChild(li);
            });
        }
    }
}

/**
 * Close the taint analysis modal.
 */
function closeTaintModal() {
    if (taintModal) {
        taintModal.classList.add('is-hidden');
    }
    taintModalOpenIndex = null;
}

// ── UI Helpers ────────────────────────────────────────────────

/**
 * Show the error banner without hiding existing results (for LLM failures).
 * @param {string} message - Error message to display.
 */
function showErrorBanner(message) {
    if (scanErrorMessage) scanErrorMessage.textContent = message;
    if (scanError) scanError.classList.remove('is-hidden');
}
