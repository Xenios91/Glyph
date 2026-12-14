/**
 * GLYPH — Shared Scan Engine
 *
 * Config-based engine shared by the dangerous-functions and behavioral-scan
 * pages. Owns the common DOM element references, the shared state, and the
 * scan / sort / paginate / stored-results machinery. Page-specific behavior
 * (endpoints, row/modal builders, LLM/taint hooks, button-state extras) is
 * supplied by each page script via the global `scanConfig` object.
 *
 * IMPORTANT: All shared state and element references are declared with `var`
 * (not `let`/`const`) so they become `window` properties. The e2e test suite
 * reassigns several of these (e.g. `lastScanData = null`) via bare-identifier
 * `page.evaluate` calls, which requires them to be global `var` bindings.
 *
 * Load order: this script must load BEFORE the page script. Both use `defer`,
 * so document order is preserved and this file's top-level bindings are in
 * place before the page script's top-level code (which populates `scanConfig`)
 * runs.
 */
'use strict';

/* ── Config ─────────────────────────────────────────────────────
 * The page script populates this object at its top level (before
 * DOMContentLoaded fires). Every hook is optional; unset hooks are skipped.
 *
 * Required:
 *   availableModelsEndpoint  string  GET, lists models + prediction tasks
 *   scanEndpoint             string  POST, runs a scan
 *   scanResultsEndpoint      string  GET/DELETE, stored report by target_name
 *   paginationStorageKey     string  localStorage key for page size
 *   createResultRow          fn(result, index) -> HTMLTableRowElement
 *
 * Optional:
 *   getSortValue             fn(key, finding, originalIndex) -> string|number
 *   afterRenderTable         fn()            post-row-render (badges, etc.)
 *   afterTargetDropdown      fn(type)        button-state updates after populate
 *   afterScanButtonState     fn()            extra button-state updates
 *   beforeScan               fn()            pre-scan reset (LLM/taint)
 *   onDisplayResults         fn(data, name)  per-display reset/pre-populate
 *   afterNoResults           fn()            button-state updates on empty
 *   afterDisplayResults      fn(data, name)  post-render (LLM/taint load)
 *   onStoredResults          fn(name)        extra stored-results work (awaitable)
 *   onDeleteStored           fn(name)        page-specific delete cleanup
 *   onCloseModal             fn()            page-specific modal-close cleanup
 *   onHideResults            fn()            page-specific hide cleanup
 *   setupExtraListeners      fn()            page-specific event listeners
 *   onEscapeKey              fn()            page-specific Escape handling
 */
var scanConfig = {};

/* ── DOM Elements (shared) ───────────────────────────────────── */

var targetTypeSelect = document.getElementById('scan-target-type');
var targetSelect = document.getElementById('scan-target-select');
var scanBtn = document.getElementById('scan-btn');
var scanSummary = document.getElementById('scan-summary');
var scanResultsContainer = document.getElementById('scan-results-container');
var scanResultsBody = document.getElementById('scan-results-body');
var noResultsMessage = document.getElementById('no-results-message');
var scanError = document.getElementById('scan-error');
var scanErrorMessage = document.getElementById('scan-error-message');
var contextModal = document.getElementById('context-modal');
var modalCloseBtn = document.getElementById('modal-close-btn');
var storedResultsBanner = document.getElementById('stored-results-banner');
var storedResultsText = document.getElementById('stored-results-text');
var viewStoredBtn = document.getElementById('view-stored-btn');
var deleteStoredBtn = document.getElementById('delete-stored-btn');
var criticalCountEl = document.getElementById('critical-count');
var highCountEl = document.getElementById('high-count');
var mediumCountEl = document.getElementById('medium-count');
var lowCountEl = document.getElementById('low-count');
var totalCountEl = document.getElementById('total-count');
var totalScannedEl = document.getElementById('total-scanned');
var scanTargetNameEl = document.getElementById('scan-target-name');

/* ── State (shared) ──────────────────────────────────────────── */

var availableModels = [];
var availablePredictions = [];
var availableBinaries = [];
var lastScanData = null;
var storedReportCache = {};
var scanInProgress = false;
var sortState = { key: null, direction: 'asc' };
var displayOrder = [];
var scanPagination = null;

/* ── Initialization ────────────────────────────────────────────
 * Boots the shared engine once the DOM is ready. This runs after every
 * deferred script (including the page script) has executed, so `scanConfig`
 * is fully populated by the time the hooks are invoked.
 */
document.addEventListener('DOMContentLoaded', () => {
    loadAvailableTargets();
    setupEventListeners();
});

/* ── Target Loading ──────────────────────────────────────────── */

/**
 * Load the available scan targets (models, prediction tasks, binaries).
 */
async function loadAvailableTargets() {
    try {
        const [modelsResponse, binariesResponse] = await Promise.all([
            fetch(scanConfig.availableModelsEndpoint),
            fetch('/api/v1/binaries/list')
        ]);

        if (!modelsResponse.ok) {
            throw new Error(`HTTP ${modelsResponse.status}: ${modelsResponse.statusText}`);
        }
        const modelsResult = await modelsResponse.json();
        const modelsData = (modelsResult && modelsResult.data) || {};
        availableModels = modelsData.models || [];
        availablePredictions = modelsData.prediction_tasks || [];

        if (binariesResponse.ok) {
            const binariesResult = await binariesResponse.json();
            availableBinaries =
                (binariesResult && binariesResult.data && binariesResult.data.items) || [];
        } else {
            availableBinaries = [];
        }

        // Support preselecting a binary via ?binary_id=<id>
        const binaryIdParam = getUrlParameter('binary_id');
        if (binaryIdParam) {
            const binary = availableBinaries.find(
                (b) => String(b.id) === String(binaryIdParam)
            );
            if (binary) {
                selectBinaryTarget(binary);
                return;
            }
        }

        updateTargetDropdown('model');
    } catch (err) {
        console.error('Failed to load available targets:', err);
        showScanError('Failed to load available targets. Please try again.');
    }
}

/**
 * Read a URL query parameter by name.
 */
function getUrlParameter(name) {
    const params = new URLSearchParams(window.location.search);
    return params.get(name);
}

/**
 * Preselect a binary target (used with ?binary_id= links).
 */
function selectBinaryTarget(binary) {
    if (targetTypeSelect) {
        targetTypeSelect.value = 'binary';
        targetTypeSelect.dispatchEvent(new Event('change'));
    }

    // Wait for the dropdown to populate, then select the binary.
    setTimeout(() => {
        if (targetSelect) {
            targetSelect.value = String(binary.id);
            updateScanButtonState();
            checkStoredResults();
        }
    }, 100);
}

/* ── Event Listeners ─────────────────────────────────────────── */

/**
 * Wire up the shared controls. Page-specific listeners are added by the
 * `scanConfig.setupExtraListeners` hook.
 */
function setupEventListeners() {
    if (targetTypeSelect) {
        targetTypeSelect.addEventListener('change', () => {
            updateTargetDropdown(targetTypeSelect.value);
        });
    }

    if (targetSelect) {
        targetSelect.addEventListener('change', () => {
            updateScanButtonState();
            checkStoredResults();
        });
    }

    if (scanBtn) {
        scanBtn.addEventListener('click', runScan);
    }

    if (modalCloseBtn) {
        modalCloseBtn.addEventListener('click', closeModal);
    }

    if (contextModal) {
        contextModal.addEventListener('click', (e) => {
            if (e.target === contextModal) {
                closeModal();
            }
        });
    }

    if (viewStoredBtn) {
        viewStoredBtn.addEventListener('click', viewStoredResults);
    }

    if (deleteStoredBtn) {
        deleteStoredBtn.addEventListener('click', deleteStoredResults);
    }

    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') {
            if (contextModal && !contextModal.classList.contains('is-hidden')) {
                closeModal();
            }
            if (typeof scanConfig.onEscapeKey === 'function') {
                scanConfig.onEscapeKey();
            }
        }
    });

    // Column sorting: clicking a sortable header sorts by that column.
    document
        .querySelectorAll('.scan-results-table th[data-sort]')
        .forEach((th) => {
            th.addEventListener('click', () => {
                toggleSort(th.getAttribute('data-sort'));
            });
        });

    if (typeof scanConfig.setupExtraListeners === 'function') {
        scanConfig.setupExtraListeners();
    }
}

/* ── Sorting ─────────────────────────────────────────────────── */

/**
 * Numeric rank used to order severity values (critical first).
 */
function severityRank(severity) {
    const ranks = { critical: 0, high: 1, medium: 2, low: 3 };
    return ranks[String(severity || '').toLowerCase()] ?? 99;
}

/**
 * Toggle the sort direction for a column (or start sorting by it).
 */
function toggleSort(key) {
    if (!lastScanData || !Array.isArray(lastScanData.results)) return;

    if (sortState.key === key) {
        sortState.direction = sortState.direction === 'asc' ? 'desc' : 'asc';
    } else {
        sortState.key = key;
        sortState.direction = 'asc';
    }

    applySort();
}

/**
 * Re-sort the display order and re-render the table.
 *
 * Uses the index-based display-order model: `displayOrder` holds indices into
 * `lastScanData.results`, so rows keep their original data-index (this is what
 * keeps per-row LLM/taint badges attached to the right finding after sorting).
 */
function applySort() {
    if (!lastScanData || !Array.isArray(lastScanData.results)) return;
    const results = lastScanData.results;

    const indices = results.map((_, i) => i);
    if (sortState.key) {
        const dir = sortState.direction === 'asc' ? 1 : -1;
        const getValue =
            typeof scanConfig.getSortValue === 'function'
                ? scanConfig.getSortValue
                : function (key, finding) {
                      if (key === 'severity') return severityRank(finding.severity);
                      return String(finding[key] || '').toLowerCase();
                  };
        indices.sort((a, b) => {
            const va = getValue(sortState.key, results[a], a);
            const vb = getValue(sortState.key, results[b], b);
            if (va < vb) return -1 * dir;
            if (va > vb) return 1 * dir;
            return a - b; // stable tie-break by original position
        });
    }
    displayOrder = indices;

    updateSortIndicators();
    renderResultsTable();
}

/**
 * Update the aria-sort attributes on the sortable headers.
 */
function updateSortIndicators() {
    document
        .querySelectorAll('.scan-results-table th[data-sort]')
        .forEach((th) => {
            const key = th.getAttribute('data-sort');
            if (key === sortState.key) {
                th.setAttribute(
                    'aria-sort',
                    sortState.direction === 'asc' ? 'ascending' : 'descending'
                );
            } else {
                th.setAttribute('aria-sort', 'none');
            }
        });
}

/**
 * Rebuild the results table body from displayOrder.
 */
function renderResultsTable() {
    if (!scanResultsBody) return;
    scanResultsBody.innerHTML = '';
    displayOrder.forEach((originalIndex) => {
        const row = scanConfig.createResultRow(
            lastScanData.results[originalIndex],
            originalIndex
        );
        scanResultsBody.appendChild(row);
    });

    if (typeof scanConfig.afterRenderTable === 'function') {
        scanConfig.afterRenderTable();
    }

    // The table body was re-rendered, so the pagination instance's cached row
    // list is stale: re-read the rows and re-apply the current page.
    if (scanPagination) {
        scanPagination.rows = Array.from(
            scanResultsBody.querySelectorAll('tr')
        );
        scanPagination._applyClientPagination();
    }
}

/* ── Target Dropdown ─────────────────────────────────────────── */

/**
 * Repopulate the target dropdown for the selected target type.
 */
function updateTargetDropdown(type) {
    if (!targetSelect) return;

    targetSelect.disabled = true;
    targetSelect.innerHTML = '<option value="">Loading...</option>';
    if (scanBtn) scanBtn.disabled = true;

    let targets;
    if (type === 'model') {
        targets = availableModels;
    } else if (type === 'prediction') {
        targets = availablePredictions;
    } else if (type === 'binary') {
        targets = availableBinaries;
    } else {
        targets = [];
    }

    if (targets.length === 0) {
        targetSelect.innerHTML =
            '<option value="">No targets available</option>';
        targetSelect.disabled = true;
        if (typeof scanConfig.afterTargetDropdown === 'function') {
            scanConfig.afterTargetDropdown(type);
        }
        return;
    }

    targetSelect.innerHTML = '<option value="">Select a target...</option>';
    targets.forEach((target) => {
        const option = document.createElement('option');
        if (type === 'binary') {
            // For binaries, value is the id and text is the name.
            option.value = target.id;
            option.textContent = target.name;
        } else {
            option.value = target;
            option.textContent = target;
        }
        targetSelect.appendChild(option);
    });

    targetSelect.disabled = false;
    if (typeof scanConfig.afterTargetDropdown === 'function') {
        scanConfig.afterTargetDropdown(type);
    }
}

/* ── Scan Button State ───────────────────────────────────────── */

/**
 * Whether the currently selected target already has results loaded or
 * findings from a previous scan.
 */
function hasScannedCurrentTarget() {
    return isCurrentTargetResultsLoaded() || hasFindingsForCurrentTarget();
}

/**
 * Enable/disable the scan button based on current state.
 */
function updateScanButtonState() {
    if (!scanBtn || !targetSelect) return;
    scanBtn.disabled =
        scanInProgress || !targetSelect.value || hasScannedCurrentTarget();
    updateViewStoredButtonState();
    if (typeof scanConfig.afterScanButtonState === 'function') {
        scanConfig.afterScanButtonState();
    }
}

/**
 * Resolve the display name of the currently selected target.
 */
function getCurrentTargetName() {
    if (!targetTypeSelect || !targetSelect || !targetSelect.value) return null;
    const targetValue = targetSelect.value;
    const type = targetTypeSelect.value;

    if (type === 'binary') {
        const binary = availableBinaries.find(
            (b) => String(b.id) === String(parseInt(targetValue, 10))
        );
        return binary ? binary.name : `Binary ${targetValue}`;
    }
    return targetValue;
}

/**
 * Whether the last scan produced findings for the current target.
 */
function hasFindingsForCurrentTarget() {
    return (
        !!lastScanData &&
        Array.isArray(lastScanData.results) &&
        lastScanData.results.length > 0 &&
        lastScanData.model_name === getCurrentTargetName()
    );
}

/* ── Scan Execution ──────────────────────────────────────────── */

/**
 * POST the scan request and return the report data.
 */
async function performScan() {
    if (!targetSelect || !targetSelect.value) {
        throw new Error('No target selected');
    }

    const targetType = targetTypeSelect ? targetTypeSelect.value : 'model';
    const targetValue = targetSelect.value;
    const targetName = getCurrentTargetName() || targetValue;

    let body;
    if (targetType === 'binary') {
        body = { binaryId: parseInt(targetValue, 10) };
    } else if (targetType === 'prediction') {
        body = { taskName: targetValue };
    } else {
        body = { modelName: targetValue };
    }

    const response = await fetch(scanConfig.scanEndpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body)
    });

    const result = await response.json().catch(() => ({}));
    if (!response.ok) {
        throw new Error(
            (result.error && result.error.message) ||
                `Scan failed (${response.status})`
        );
    }

    return { data: result.data, targetName };
}

/**
 * Run a scan for the selected target.
 */
async function runScan() {
    if (scanInProgress || !targetSelect || !targetSelect.value) return;

    setScanLoading(true);
    scanInProgress = true;
    hideResults();
    hideError();
    hideStoredResultsBanner();
    if (typeof scanConfig.beforeScan === 'function') {
        scanConfig.beforeScan();
    }

    try {
        const { data, targetName } = await performScan();
        displayResults(data, targetName);
        // The fresh scan just overwrote the stored report for this target.
        storedReportCache[targetName] = data;
        checkStoredResults();
    } catch (err) {
        console.error('Scan failed:', err);
        showScanError(err.message || 'Scan failed. Please try again.');
    } finally {
        scanInProgress = false;
        setScanLoading(false);
    }
}

/**
 * Toggle the scan button between its normal and loading states.
 */
function setScanLoading(loading) {
    if (!scanBtn) return;

    if (loading) {
        scanBtn.disabled = true;
    } else {
        updateScanButtonState();
    }

    const btnText = scanBtn.querySelector('.btn-text');
    const btnLoading = scanBtn.querySelector('.btn-loading');
    if (btnText) btnText.classList.toggle('is-hidden', loading);
    if (btnLoading) btnLoading.classList.toggle('is-hidden', !loading);
}

/* ── Results Display ─────────────────────────────────────────── */

/**
 * Render the scan summary, severity cards, and results table.
 */
function displayResults(data, targetName) {
    if (!data) return;

    lastScanData = data;
    scanTargetNameEl.textContent = targetName || data.model_name || '';
    criticalCountEl.textContent = data.critical_count || 0;
    highCountEl.textContent = data.high_count || 0;
    mediumCountEl.textContent = data.medium_count || 0;
    lowCountEl.textContent = data.low_count || 0;
    totalCountEl.textContent = data.total_found || 0;
    totalScannedEl.textContent = data.total_functions_scanned || 0;

    const results = data.results || [];
    sortState = { key: null, direction: 'asc' };
    displayOrder = results.map((_, i) => i);

    // Page-specific per-display reset / pre-population (e.g. LLM/taint state).
    if (typeof scanConfig.onDisplayResults === 'function') {
        scanConfig.onDisplayResults(data, targetName);
    }

    updateScanButtonState();

    if (displayOrder.length === 0) {
        scanSummary.classList.remove('is-hidden');
        noResultsMessage.classList.remove('is-hidden');
        scanResultsContainer.classList.add('is-hidden');
        if (typeof scanConfig.afterNoResults === 'function') {
            scanConfig.afterNoResults();
        }
        return;
    }

    scanSummary.classList.remove('is-hidden');
    scanResultsContainer.classList.remove('is-hidden');
    noResultsMessage.classList.add('is-hidden');
    updateSortIndicators();
    renderResultsTable();

    if (typeof scanConfig.afterDisplayResults === 'function') {
        scanConfig.afterDisplayResults(data, targetName);
    }

    if (typeof Pagination !== 'undefined') {
        const paginationEl = document.getElementById('scan-results-pagination');
        if (paginationEl) {
            paginationEl.classList.remove('is-hidden');
            scanPagination = new window.Glyph.common.Pagination({
                tableSelector: '.scan-results-table',
                paginationSelector: '#scan-results-pagination',
                defaultPageSize: 10,
                pageSizes: [10, 25, 50, 100],
                storageKey: scanConfig.paginationStorageKey
            });
            scanPagination.init();
        }
    }
}

/* ── Stored Results ──────────────────────────────────────────── */

/**
 * Check whether the current target has a stored scan report and show/hide the
 * banner accordingly. When a stored report exists but no results are currently
 * on screen, the report is displayed immediately.
 */
async function checkStoredResults() {
    const targetName = getCurrentTargetName();
    if (!targetName) {
        hideStoredResultsBanner();
        updateViewStoredButtonState();
        return;
    }

    let report = storedReportCache[targetName];
    if (!report) {
        try {
            const response = await fetch(
                `${scanConfig.scanResultsEndpoint}?target_name=${encodeURIComponent(targetName)}`
            );
            if (!response.ok) {
                updateViewStoredButtonState();
                return;
            }
            const result = await response.json().catch(() => ({}));
            report = (result && result.data) || null;
            if (report) {
                storedReportCache[targetName] = report;
            }
        } catch (err) {
            console.error('Failed to check stored results:', err);
            updateViewStoredButtonState();
            return;
        }
    }

    // Guard against the target changing while the request was in flight.
    if (getCurrentTargetName() !== targetName) return;

    if (!report) {
        hideStoredResultsBanner();
        updateViewStoredButtonState();
        return;
    }

    const count = report.total_found || 0;
    if (storedResultsText) {
        storedResultsText.textContent = `Stored scan results available for this target (${count} finding${count === 1 ? '' : 's'}).`;
    }
    if (storedResultsBanner) storedResultsBanner.classList.remove('is-hidden');

    // Page-specific stored-results work (e.g. refresh the stored-LLM flag).
    if (typeof scanConfig.onStoredResults === 'function') {
        await scanConfig.onStoredResults(targetName);
    }

    if (!hasFindingsForCurrentTarget()) {
        displayResults(report, targetName);
    }

    updateViewStoredButtonState();
}

/**
 * Show the cached stored report for the current target.
 */
function viewStoredResults() {
    const targetName = getCurrentTargetName();
    const report = targetName ? storedReportCache[targetName] : null;
    if (!report || !Array.isArray(report.results)) return;
    displayResults(report, targetName);
    updateViewStoredButtonState();
    checkStoredResults();
}

/**
 * Whether the current target's results are already displayed.
 */
function isCurrentTargetResultsLoaded() {
    const targetName = getCurrentTargetName();
    return !!(targetName && lastScanData && lastScanData.model_name === targetName);
}

/**
 * Enable/disable the "View Stored Results" button.
 */
function updateViewStoredButtonState() {
    if (!viewStoredBtn) return;
    const targetName = getCurrentTargetName();
    const hasStoredReport = !!(targetName && storedReportCache[targetName]);
    viewStoredBtn.disabled =
        scanInProgress || !hasStoredReport || isCurrentTargetResultsLoaded();
}

/**
 * Delete the stored scan report for the current target.
 */
async function deleteStoredResults() {
    const targetName = getCurrentTargetName();
    if (!targetName || !deleteStoredBtn) return;

    const btnText = deleteStoredBtn.querySelector('.btn-text');
    const btnLoading = deleteStoredBtn.querySelector('.btn-loading');
    deleteStoredBtn.disabled = true;
    if (btnText) btnText.classList.add('is-hidden');
    if (btnLoading) btnLoading.classList.remove('is-hidden');

    try {
        const response = await fetch(
            `${scanConfig.scanResultsEndpoint}?target_name=${encodeURIComponent(targetName)}`,
            { method: 'DELETE' }
        );
        if (!response.ok) {
            throw new Error(`HTTP ${response.status}`);
        }
        delete storedReportCache[targetName];
        if (typeof scanConfig.onDeleteStored === 'function') {
            scanConfig.onDeleteStored(targetName);
        }
        hideStoredResultsBanner();
        updateScanButtonState();
    } catch (err) {
        console.error('Failed to delete stored results:', err);
        showScanError('Failed to delete stored scan results.');
    } finally {
        deleteStoredBtn.disabled = false;
        if (btnText) btnText.classList.remove('is-hidden');
        if (btnLoading) btnLoading.classList.add('is-hidden');
    }
}

/**
 * Hide the stored results banner.
 */
function hideStoredResultsBanner() {
    if (storedResultsBanner) {
        storedResultsBanner.classList.add('is-hidden');
    }
    updateViewStoredButtonState();
}

/* ── Modal ───────────────────────────────────────────────────── */

/**
 * Close the finding detail modal.
 */
function closeModal() {
    if (contextModal) {
        contextModal.classList.add('is-hidden');
    }
    if (typeof scanConfig.onCloseModal === 'function') {
        scanConfig.onCloseModal();
    }
}

/* ── UI Helpers ──────────────────────────────────────────────── */

/**
 * Hide all results-related UI.
 */
function hideResults() {
    if (scanSummary) scanSummary.classList.add('is-hidden');
    if (scanResultsContainer) scanResultsContainer.classList.add('is-hidden');
    if (noResultsMessage) noResultsMessage.classList.add('is-hidden');
    hideStoredResultsBanner();
    if (typeof scanConfig.onHideResults === 'function') {
        scanConfig.onHideResults();
    }
}

/**
 * Show a scan error message.
 */
function showScanError(message) {
    hideResults();
    if (scanErrorMessage) {
        scanErrorMessage.textContent = message;
    }
    if (scanError) {
        scanError.classList.remove('is-hidden');
    }
}

/**
 * Hide the scan error message.
 */
function hideError() {
    if (scanError) {
        scanError.classList.add('is-hidden');
    }
}

/* ── Namespace ─────────────────────────────────────────────────
 * Expose the shared engine under window.Glyph.scan. The bare-identifier
 * globals above (lastScanData, displayResults, updateScanButtonState, ...)
 * remain as backward-compatible aliases for existing callers and the e2e
 * suite.
 */
window.Glyph = window.Glyph || {};
window.Glyph.scan = {
    config: scanConfig,
    loadAvailableTargets,
    getUrlParameter,
    selectBinaryTarget,
    setupEventListeners,
    severityRank,
    toggleSort,
    applySort,
    updateSortIndicators,
    renderResultsTable,
    updateTargetDropdown,
    hasScannedCurrentTarget,
    updateScanButtonState,
    getCurrentTargetName,
    hasFindingsForCurrentTarget,
    performScan,
    runScan,
    setScanLoading,
    displayResults,
    checkStoredResults,
    viewStoredResults,
    isCurrentTargetResultsLoaded,
    updateViewStoredButtonState,
    deleteStoredResults,
    hideStoredResultsBanner,
    closeModal,
    hideResults,
    showScanError,
    hideError
};
