/**
 * Glyph - Dangerous Function Scanner JavaScript
 * Handles scanning binaries for dangerous/insecure functions
 * and displaying results with severity indicators and usage context.
 */
'use strict';

// ── DOM Elements ──────────────────────────────────────────────

const targetTypeSelect = document.getElementById('scan-target-type');
const targetSelect = document.getElementById('scan-target-select');
const scanBtn = document.getElementById('scan-btn');
const scanSummary = document.getElementById('scan-summary');
const scanResultsContainer = document.getElementById('scan-results-container');
const scanResultsBody = document.getElementById('scan-results-body');
const noResultsMessage = document.getElementById('no-results-message');
const scanError = document.getElementById('scan-error');
const scanErrorMessage = document.getElementById('scan-error-message');
const contextModal = document.getElementById('context-modal');
const modalCloseBtn = document.getElementById('modal-close-btn');

// Stored scan results banner elements
const storedResultsBanner = document.getElementById('stored-results-banner');
const storedResultsText = document.getElementById('stored-results-text');
const viewStoredBtn = document.getElementById('view-stored-btn');
const clearStoredBtn = document.getElementById('clear-stored-btn');
const deleteStoredBtn = document.getElementById('delete-stored-btn');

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

// Severity count elements
const criticalCountEl = document.getElementById('critical-count');
const highCountEl = document.getElementById('high-count');
const mediumCountEl = document.getElementById('medium-count');
const lowCountEl = document.getElementById('low-count');
const totalCountEl = document.getElementById('total-count');
const totalScannedEl = document.getElementById('total-scanned');
const scanTargetNameEl = document.getElementById('scan-target-name');

// ── State ─────────────────────────────────────────────

let availableModels = [];
let availablePredictions = [];
let availableBinaries = [];

// Last scan report data (findings are sent to the LLM endpoint from here)
let lastScanData = null;
// Cached stored scan reports keyed by target name (filled on target selection)
let storedReportCache = {};
// True while a scan request is in flight (prevents concurrent scans/LLM runs)
let scanInProgress = false;
// Per-row LLM results keyed by row index:
// {status, analysis, error, model, source: 'stored'|'fresh', modifiedAt?, elapsedMs?}
let llmResults = {};
// Current display order: original indices into lastScanData.results in the
// order the rows are rendered. LLM state is keyed by the original index, so
// rows must keep their original data-index even after sorting.
let displayOrder = [];
// Active column sort: {key: string|null, direction: 'asc'|'desc'}
let sortState = { key: null, direction: 'asc' };
// Pagination instance for the results table, kept so sorting can refresh
// its cached row list after the table body is re-rendered.
let scanPagination = null;
// Row indices whose LLM analysis is currently in flight (spinner shown in the LLM cell)
let llmPendingIndices = new Set();
// Row index currently open in the LLM modal
let llmModalOpenIndex = null;
// Taint analysis results keyed by the original row index, so results stay
// attached to their finding after column sorting (same pattern as llmResults).
let taintResults = {};
// Row indices whose taint analysis is currently in flight
let taintPendingIndices = new Set();
// True while the batch taint analysis request is in flight
let taintBatchInProgress = false;
// Row index currently open in the taint modal
let taintModalOpenIndex = null;
// Original row index currently open in the context modal (drives the
// per-finding "Run Taint Analysis" button).
let contextModalOpenIndex = null;
// True when the current target has stored LLM analysis results in the DB.
let hasStoredLlmResults = false;

// ── Initialization ────────────────────────────────────────────

document.addEventListener('DOMContentLoaded', () => {
    loadAvailableTargets();
    setupEventListeners();
});

/**
 * Load available models, prediction tasks, and binaries from the API.
 */
async function loadAvailableTargets() {
    try {
        const [modelsResponse, binariesResponse] = await Promise.all([
            fetch('/api/v1/dangerous-functions/available-models'),
            fetch('/api/v1/binaries/list')
        ]);

        if (!modelsResponse.ok) {
            throw new Error(`HTTP ${modelsResponse.status}: ${modelsResponse.statusText}`);
        }
        const modelsResult = await modelsResponse.json();
        const modelsData = modelsResult.data;
        availableModels = modelsData.models || [];
        availablePredictions = modelsData.prediction_tasks || [];

        if (binariesResponse.ok) {
            const binariesResult = await binariesResponse.json();
            availableBinaries = binariesResult.data?.items || [];
        }

        // Check for binary_id URL parameter before populating dropdowns
        const binaryId = getUrlParameter('binary_id');
        if (binaryId) {
            const binary = availableBinaries.find(b => String(b.id) === String(binaryId));
            if (binary) {
                selectBinaryTarget(binary);
                return;
            }
        }

        updateTargetDropdown('model');
    } catch (error) {
        console.error('Failed to load available targets:', error);
        showScanError('Failed to load available targets. Please try again.');
    }
}

/**
 * Read a URL query parameter.
 * @param {string} name - Parameter name.
 * @returns {string|null} Parameter value or null.
 */
function getUrlParameter(name) {
    const params = new URLSearchParams(window.location.search);
    return params.get(name);
}

/**
 * Pre-select a binary as the scan target.
 * @param {Object} binary - Binary object with id and name.
 */
function selectBinaryTarget(binary) {
    if (targetTypeSelect) {
        targetTypeSelect.value = 'binary';
        targetTypeSelect.dispatchEvent(new Event('change'));
    }

    // Wait for dropdown to populate, then select
    setTimeout(() => {
        if (targetSelect) {
            targetSelect.value = String(binary.id);
            updateScanButtonState();
            checkStoredResults();
        }
    }, 100);
}

/**
 * Setup event listeners for controls.
 */
function setupEventListeners() {
    if (targetTypeSelect) {
        targetTypeSelect.addEventListener('change', (e) => {
            updateTargetDropdown(e.target.value);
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

    // Close modal on background click
    if (contextModal) {
        contextModal.addEventListener('click', (e) => {
            if (e.target === contextModal) {
                closeModal();
            }
        });
    }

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

    if (viewStoredBtn) {
        viewStoredBtn.addEventListener('click', viewStoredResults);
    }

    if (clearStoredBtn) {
        clearStoredBtn.addEventListener('click', clearStoredResults);
    }

    if (deleteStoredBtn) {
        deleteStoredBtn.addEventListener('click', deleteStoredResults);
    }

    // Close modals on Escape key
    document.addEventListener('keydown', (e) => {
        if (e.key !== 'Escape') return;
        if (contextModal && !contextModal.classList.contains('is-hidden')) {
            closeModal();
        }
        if (llmModal && !llmModal.classList.contains('is-hidden')) {
            closeLlmModal();
        }
        if (taintModal && !taintModal.classList.contains('is-hidden')) {
            closeTaintModal();
        }
    });

    // Column sorting: clicking a sortable table header sorts the results
    // table by that column (toggles direction on repeat clicks).
    document.querySelectorAll('.scan-results-table th[data-sort]').forEach((th) => {
        th.addEventListener('click', () => {
            toggleSort(th.getAttribute('data-sort'));
        });
    });
}

// ── Column Sorting ────────────────────────────────────────────

/**
 * Numeric sort order for severity levels (Critical first), mirroring the
 * backend catalog order so the table can be sorted by severity rank.
 * @param {string} severity - Severity label.
 * @returns {number}
 */
function severityRank(severity) {
    const rank = { critical: 0, high: 1, medium: 2, low: 3 };
    return rank[String(severity || '').toLowerCase()] ?? 99;
}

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

/**
 * Toggle the sort on a column. Clicking the currently sorted column flips
 * its direction; clicking a different column sorts ascending.
 * @param {string} key - Column key from the header's data-sort attribute.
 */
function toggleSort(key) {
    if (!lastScanData || !Array.isArray(lastScanData.results)) return;

    if (sortState.key === key) {
        sortState.direction = sortState.direction === 'asc' ? 'desc' : 'asc';
    } else {
        sortState = { key, direction: 'asc' };
    }

    applySort();
}

/**
 * Sort the displayed rows according to sortState and re-render the table
 * body. Rows keep their original data-index so LLM badges stay attached to
 * the right finding.
 */
function applySort() {
    if (!lastScanData || !Array.isArray(lastScanData.results)) return;
    const results = lastScanData.results;

    const indices = results.map((_, i) => i);
    if (sortState.key) {
        const dir = sortState.direction === 'asc' ? 1 : -1;
        indices.sort((a, b) => {
            const va = getSortValue(sortState.key, results[a], a);
            const vb = getSortValue(sortState.key, results[b], b);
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
 * Update the aria-sort attribute and indicator on the table headers.
 */
function updateSortIndicators() {
    document.querySelectorAll('.scan-results-table th[data-sort]').forEach((th) => {
        if (th.getAttribute('data-sort') === sortState.key) {
            th.setAttribute('aria-sort', sortState.direction === 'asc' ? 'ascending' : 'descending');
        } else {
            th.setAttribute('aria-sort', 'none');
        }
    });
}

/**
 * Render the results table body using the current display order.
 */
function renderResultsTable() {
    if (!scanResultsBody) return;
    scanResultsBody.innerHTML = '';
    displayOrder.forEach((originalIndex) => {
        const row = createResultRow(lastScanData.results[originalIndex], originalIndex);
        scanResultsBody.appendChild(row);
    });
    renderLlmBadges();
    renderTaintBadges();

    // The table body was re-rendered, so the pagination instance's cached
    // row list is stale: re-read the rows and re-apply the current page.
    if (scanPagination) {
        const table = document.querySelector('.scan-results-table');
        const tbody = table ? table.querySelector('tbody') : null;
        if (tbody) {
            scanPagination.rows = Array.from(tbody.querySelectorAll('tr'));
            scanPagination._applyClientPagination();
        }
    }
}

/**
 * Update the target dropdown based on selected target type.
 * @param {string} type - 'model', 'prediction', or 'binary'
 */
function updateTargetDropdown(type) {
    if (!targetSelect) return;

    targetSelect.disabled = true;
    targetSelect.innerHTML = '<option value="">Loading...</option>';
    scanBtn.disabled = true;
    updateLlmButtonState();
    updateViewStoredButtonState();
    updateTaintAllButtonState();

    let targets;
    if (type === 'model') {
        targets = availableModels;
    } else if (type === 'prediction') {
        targets = availablePredictions;
    } else if (type === 'binary') {
        targets = availableBinaries;
    } else {
        targets = availableModels;
    }

    if (targets.length === 0) {
        targetSelect.innerHTML = '<option value="">No targets available</option>';
        targetSelect.disabled = true;
        updateViewStoredButtonState();
        updateTaintAllButtonState();
        return;
    }

    targetSelect.innerHTML = '<option value="">Select a target...</option>';
    targets.forEach((target) => {
        const option = document.createElement('option');
        if (type === 'binary') {
            // For binaries, value is the id and text is the name
            option.value = target.id;
            option.textContent = target.name;
        } else {
            option.value = target;
            option.textContent = target;
        }
        targetSelect.appendChild(option);
    });

    targetSelect.disabled = false;
    updateLlmButtonState();
    updateViewStoredButtonState();
    updateTaintAllButtonState();
}

/**
 * True when a scan has already been performed for the currently selected
 * target, either a fresh scan in this session or a stored report that has
 * been loaded for the target (freshly scanned or restored from the database).
 * The scan button is disabled in that state to avoid redundant scans; it is
 * re-enabled when the stored results are deleted or the target changes.
 * @returns {boolean} Whether the current target has already been scanned.
 */
function hasScannedCurrentTarget() {
    return isCurrentTargetResultsLoaded() || hasFindingsForCurrentTarget();
}

/**
 * Update scan button state based on target selection.
 * The button is disabled while no target is selected, while a scan is in
 * flight, and once a scan has already been performed for the selected target
 * (its results are on screen from a fresh scan or a restored stored report).
 * The "Check with LLM" button follows the same target-selection rule.
 */
function updateScanButtonState() {
    if (!scanBtn || !targetSelect) return;
    scanBtn.disabled =
        scanInProgress || !targetSelect.value || hasScannedCurrentTarget();
    updateLlmButtonState();
    updateViewStoredButtonState();
    updateTaintAllButtonState();
}

// ── Scan Execution ────────────────────────────────────────────

/**
 * Determine the display name of the currently selected target.
 * @returns {string|null} Target name, or null when no target is selected.
 */
function getCurrentTargetName() {
    if (!targetTypeSelect || !targetSelect || !targetSelect.value) return null;

    const targetType = targetTypeSelect.value;
    const targetValue = targetSelect.value;

    if (targetType === 'binary') {
        const binary = availableBinaries.find(b => b.id === parseInt(targetValue, 10));
        return binary ? binary.name : `Binary ${targetValue}`;
    }
    return targetValue;
}

/**
 * True when the last scan produced findings for the currently selected target.
 * @returns {boolean} Whether findings are available for the current target.
 */
function hasFindingsForCurrentTarget() {
    return !!(
        lastScanData &&
        Array.isArray(lastScanData.results) &&
        lastScanData.results.length > 0 &&
        lastScanData.model_name === getCurrentTargetName()
    );
}

/**
 * Perform a scan request for the currently selected target.
 * @returns {Promise<{data: Object, targetName: string}>} Scan report data and display name.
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
    } else if (targetType === 'model') {
        body = { modelName: targetValue };
    } else {
        body = { taskName: targetValue };
    }

    const response = await fetch('/api/v1/dangerous-functions/scan', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
    });

    const result = await response.json();

    if (!response.ok) {
        const errorMsg = result.error?.message || `Scan failed (${response.status})`;
        throw new Error(errorMsg);
    }

    return { data: result.data, targetName };
}

/**
 * Run the dangerous function scan.
 */
async function runScan() {
    if (!targetSelect || !targetSelect.value) return;

    // UI: Show loading state
    setScanLoading(true);
    scanInProgress = true;
    hideResults();
    hideError();
    hideStoredResultsBanner();
    resetLlmState();
    resetTaintState();

    try {
        const { data, targetName } = await performScan();
        displayResults(data, targetName);
        // The fresh scan just overwrote the stored report for this target
        storedReportCache[targetName] = data;
        // Re-evaluate the banner now that this target has a stored report
        checkStoredResults();
    } catch (error) {
        console.error('Scan failed:', error);
        showScanError(error.message || 'Scan failed. Please try again.');
    } finally {
        scanInProgress = false;
        setScanLoading(false);
    }
}

/**
 * Set the scan button loading state.
 * @param {boolean} loading - Whether the scan is in progress.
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

// ── Results Display ───────────────────────────────────────────

/**
 * Display scan results.
 * @param {Object} data - Scan report data.
 * @param {string} targetName - Name of the scanned target.
 */
function displayResults(data, targetName) {
    // Update summary
    if (scanTargetNameEl) scanTargetNameEl.textContent = targetName;
    if (criticalCountEl) criticalCountEl.textContent = data.critical_count || 0;
    if (highCountEl) highCountEl.textContent = data.high_count || 0;
    if (mediumCountEl) mediumCountEl.textContent = data.medium_count || 0;
    if (lowCountEl) lowCountEl.textContent = data.low_count || 0;
    if (totalCountEl) totalCountEl.textContent = data.total_found || 0;
    if (totalScannedEl) totalScannedEl.textContent = data.total_functions_scanned || 0;

    const results = data.results || [];

    // New scan: reset LLM and sort state (stored results are re-fetched below)
    lastScanData = data;
    llmResults = {};
    llmPendingIndices.clear();
    llmModalOpenIndex = null;
    sortState = { key: null, direction: 'asc' };
    displayOrder = results.map((_, i) => i);

    // A fresh scan resets stored taint results; a restored stored report
    // carries its previously stored taint results for pre-population.
    taintResults = {};
    taintPendingIndices.clear();
    taintModalOpenIndex = null;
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

    // A scan has now been performed (or a stored report restored) for this
    // target, so the Scan button must be disabled until the target changes
    // or the stored results are deleted.
    updateScanButtonState();

    if (results.length === 0) {
        // No dangerous functions found
        scanSummary.classList.remove('is-hidden');
        scanResultsContainer.classList.add('is-hidden');
        noResultsMessage.classList.remove('is-hidden');
        updateLlmButtonState();
        updateTaintAllButtonState();
        return;
    }

    // Show results
    scanSummary.classList.remove('is-hidden');
    scanResultsContainer.classList.remove('is-hidden');
    noResultsMessage.classList.add('is-hidden');

    // Build results table (in the current display order; unsorted after a new scan)
    updateSortIndicators();
    renderResultsTable();
    updateLlmButtonState();
    updateTaintAllButtonState();

    // Pre-populate badges from stored LLM results for this target (non-blocking)
    loadStoredLlmResults(data.model_name);

    // Initialize pagination
    const paginationEl = document.getElementById('scan-results-pagination');
    if (paginationEl) {
        paginationEl.classList.remove('is-hidden');
        scanPagination = new Pagination({
            tableSelector: '.scan-results-table',
            paginationSelector: '#scan-results-pagination',
            defaultPageSize: 10,
            pageSizes: [10, 25, 50, 100],
            storageKey: 'glyph_scan_results_page_size'
        });
        scanPagination.init();
    }
}

// ── Stored Scan Results ───────────────────────────────────────

/**
 * Check whether the currently selected target has stored scan results and
 * show the banner when it does. When the target has a stored report but no
 * scan results are currently displayed on the page, the stored report (and
 * its stored LLM analysis results) is displayed immediately, so results
 * appear dynamically on target selection instead of only after a page
 * refresh or an explicit click.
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
                `/api/v1/dangerous-functions/scan-results?target_name=${encodeURIComponent(targetName)}`
            );
            if (!response.ok) {
                updateViewStoredButtonState();
                return;
            }
            const result = await response.json();
            report = result.data || null;
            storedReportCache[targetName] = report;
        } catch (error) {
            console.warn('Failed to check stored scan results:', error);
            updateViewStoredButtonState();
            return;
        }
    }

    // A target may have been changed while the request was in flight
    if (getCurrentTargetName() !== targetName) return;

    // The banner shows whenever a stored scan report exists for the target,
    // even when the report has no findings (a zero-finding scan is still
    // worth restoring later).
    if (!report) {
        hideStoredResultsBanner();
        updateViewStoredButtonState();
        return;
    }

    if (storedResultsText) {
        storedResultsText.textContent =
            `Stored scan results available for this target ` +
            `(${report.total_found || 0} finding${(report.total_found || 0) === 1 ? '' : 's'}).`;
    }
    if (storedResultsBanner) storedResultsBanner.classList.remove('is-hidden');

    // Decide whether "Clear LLM Results" is actionable for this target.
    await refreshStoredLlmFlag(targetName);

    // Dynamically show the stored scan results (and their LLM analysis
    // badges) as soon as the target is selected. If results for this target
    // are already on screen (e.g., right after a fresh scan or a manual
    // "View Stored Results"), skip the re-render to avoid a flicker.
    if (!hasFindingsForCurrentTarget()) {
        displayResults(report, targetName);
    }

    // The stored report is now on screen (or was already), so the
    // "View Stored Results" button has nothing left to load.
    updateViewStoredButtonState();
}

/**
 * Display the cached stored scan results for the current target.
 */
function viewStoredResults() {
    const targetName = getCurrentTargetName();
    const report = targetName ? storedReportCache[targetName] : null;
    if (!report || !Array.isArray(report.results)) return;
    displayResults(report, targetName);
    // The stored report is now on screen, so the "View Stored Results"
    // button no longer has anything to load.
    updateViewStoredButtonState();
    // The stored report is still in the database, so re-check the banner
    // instead of hiding it.
    checkStoredResults();
}

/**
 * True when the results currently displayed on the page belong to the
 * currently selected target (from a fresh scan or a loaded stored report).
 * @returns {boolean} Whether the current target's results are on screen.
 */
function isCurrentTargetResultsLoaded() {
    const targetName = getCurrentTargetName();
    return !!(targetName && lastScanData && lastScanData.model_name === targetName);
}

/**
 * Enable the "View Stored Results" button only while the current target has
 * a stored report whose results are not already displayed on the page. Once
 * the stored results have been loaded (or a fresh scan ran for the target),
 * the button is disabled until the target changes or the results are
 * cleared/deleted.
 */
function updateViewStoredButtonState() {
    if (!viewStoredBtn) return;
    const targetName = getCurrentTargetName();
    const hasStoredReport = !!(targetName && storedReportCache[targetName]);
    viewStoredBtn.disabled =
        scanInProgress || !hasStoredReport || isCurrentTargetResultsLoaded();
}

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
 * Delete the stored scan report and LLM results for the current target.
 *
 * Both the scan report and the stored LLM results are removed, and the
 * results display is reset so no stale data remains on the page.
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
            `/api/v1/dangerous-functions/scan-results?target_name=${encodeURIComponent(targetName)}`,
            { method: 'DELETE' }
        );
        if (!response.ok) {
            throw new Error(`HTTP ${response.status}`);
        }
        delete storedReportCache[targetName];
        // The scan report and LLM results are gone, so reset the in-memory
        // state and clear the results display for this target.
        if (lastScanData && lastScanData.model_name === targetName) {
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
        hideStoredResultsBanner();
        // The stored report is gone, so a new scan is possible again for this
        // target: re-enable the Scan button.
        updateScanButtonState();
    } catch (error) {
        console.error('Failed to delete stored scan results:', error);
        showScanError('Failed to delete stored scan results. Please try again.');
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
    if (storedResultsBanner) storedResultsBanner.classList.add('is-hidden');
    updateViewStoredButtonState();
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

/**
 * Create a table row for a scan result.
 * @param {Object} result - Scan result object.
 * @param {number} index - Row index for data attribute.
 * @returns {HTMLTableRowElement}
 */
function createResultRow(result, index) {
    const row = document.createElement('tr');
    row.setAttribute('data-index', index);
    row.classList.add('hover-row');
    row.style.cursor = 'pointer';

    const severityClass = result.severity.toLowerCase();
    const entrypoint = result.entrypoint ? '0x' + result.entrypoint : 'N/A';

    row.innerHTML = `
        <td>${escapeHtml(result.function_name)}</td>
        <td>${escapeHtml(result.containing_function)}</td>
        <td><span class="severity-badge ${severityClass}">${escapeHtml(result.severity)}</span></td>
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
        modalSeverity.innerHTML = `<span class="severity-badge ${severityClass}">${escapeHtml(result.severity)}</span>`;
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

/**
 * Close the usage context modal.
 */
function closeModal() {
    if (contextModal) {
        contextModal.classList.add('is-hidden');
    }
    contextModalOpenIndex = null;
    updateTaintButtonState();
}

// ── LLM Analysis ──────────────────────────────────────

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
 *  - a checkbox (checked when the sink is user-reachable) plus a short
 *    status label on success.
 *
 * Clicking the badge/checkbox opens the taint analysis modal for that row.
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

        const label = document.createElement('label');
        label.className = 'taint-checkbox-label';
        label.title = impacted
            ? 'Taint analysis found user input can reach this sink'
            : 'Taint analysis found no user input reaching this sink';

        const checkbox = document.createElement('input');
        checkbox.type = 'checkbox';
        checkbox.className = 'taint-checkbox';
        checkbox.checked = impacted;
        checkbox.setAttribute(
            'aria-label',
            impacted
                ? `User input can reach the sink of ${findingName}`
                : `User input cannot reach the sink of ${findingName}`
        );
        checkbox.addEventListener('click', (e) => {
            e.stopPropagation();
            openTaintModal(index);
        });
        checkbox.addEventListener('change', (e) => {
            // State is canonical: clicking opens the modal instead of toggling.
            e.preventDefault();
            checkbox.checked = impacted;
        });

        const status = document.createElement('span');
        status.className = impacted
            ? 'taint-status-text taint-status-impacted'
            : 'taint-status-text taint-status-safe';
        status.textContent = impacted ? 'User-reachable' : 'Not reachable';

        label.appendChild(checkbox);
        label.appendChild(status);
        cell.innerHTML = '';
        cell.appendChild(label);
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
                : escapeHtml(entry.analysis || '');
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
    if (taintRiskSection) taintRiskSection.style.display = isSuccess ? '' : 'none';
    if (taintCallersSection) taintCallersSection.style.display = isSuccess ? '' : 'none';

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
                    <td>${escapeHtml(c.function_name)}</td>
                    <td>${escapeHtml(ep)}</td>
                    <td>${escapeHtml(String(c.depth))}</td>
                    <td>${escapeHtml(flags.join(', ') || '—')}</td>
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
 * Hide all results sections.
 */
function hideResults() {
    if (scanSummary) scanSummary.classList.add('is-hidden');
    if (scanResultsContainer) scanResultsContainer.classList.add('is-hidden');
    if (noResultsMessage) noResultsMessage.classList.add('is-hidden');
    hideStoredResultsBanner();
}

/**
 * Show a scan error message.
 * @param {string} message - Error message to display.
 */
function showScanError(message) {
    hideResults();
    if (scanErrorMessage) scanErrorMessage.textContent = message;
    if (scanError) scanError.classList.remove('is-hidden');
}

/**
 * Show the error banner without hiding existing results (for LLM failures).
 * @param {string} message - Error message to display.
 */
function showErrorBanner(message) {
    if (scanErrorMessage) scanErrorMessage.textContent = message;
    if (scanError) scanError.classList.remove('is-hidden');
}

/**
 * Hide the scan error message.
 */
function hideError() {
    if (scanError) scanError.classList.add('is-hidden');
}

/**
 * Escape HTML to prevent XSS when rendering user data.
 * @param {string} text - Text to escape.
 * @returns {string}
 */
function escapeHtml(text) {
    if (text === null || text === undefined) return '';
    const div = document.createElement('div');
    div.appendChild(document.createTextNode(String(text)));
    return div.innerHTML;
}
