/**
 * GLYPH — Behavioral Scan Page
 *
 * Scans a model, prediction task, or binary for malware-associated
 * behaviors using the behavioral signature catalog. Mirrors the
 * dangerous-functions scanner conventions (fetch patterns, JSON
 * envelope handling, sort/paginate, modal behavior, button loading
 * states) but without any LLM or taint-analysis features.
 *
 * The shared scan machinery (common DOM elements, shared state, target
 * loading, sorting, pagination, stored results, and scan execution) lives in
 * `scan_shared.js`, which must be loaded before this file. This file keeps the
 * behavioral-specific behavior: the finding detail modal and the `scanConfig`
 * object that wires the shared engine to the behavioral endpoints and the two
 * behavioral-specific cleanup hooks.
 */
'use strict';

/* ── Page-specific DOM Elements (finding detail modal) ───────── */
// (The shared target/scan/results/banner elements live in scan_shared.js.)

const modalBehaviorNameEl = document.getElementById('modal-behavior-name');
const modalBehaviorCategoryEl = document.getElementById('modal-behavior-category');
const modalContainingFunctionEl = document.getElementById('modal-containing-function');
const modalSeverityEl = document.getElementById('modal-severity');
const modalAttckEl = document.getElementById('modal-attck');
const modalDescriptionEl = document.getElementById('modal-description');
const modalMatchedEvidenceEl = document.getElementById('modal-matched-evidence');
const containingCodeSection = document.getElementById('containing-code-section');
const modalContainingCodeEl = document.getElementById('modal-containing-code');

/* ── Shared Engine Configuration ─────────────────────────────── */
// Wires the shared scan engine (scan_shared.js) to the behavioral page. No
// LLM/taint hooks are supplied, so the engine runs in its plain scan mode.
scanConfig.availableModelsEndpoint = '/api/v1/behavioral-scans/available-models';
scanConfig.scanEndpoint = '/api/v1/behavioral-scans/scan';
scanConfig.scanResultsEndpoint = '/api/v1/behavioral-scans/scan-results';
scanConfig.paginationStorageKey = 'glyph_behavioral_scan_results_page_size';
scanConfig.createResultRow = createResultRow;
// The engine's default getSortValue (severity rank + lowercase) matches the
// behavioral columns, so no override is needed.
scanConfig.onDeleteStored = function (name) {
    // Drop the on-screen results for this target once its report is deleted.
    if (lastScanData && lastScanData.model_name === name) {
        lastScanData = null;
        hideResults();
    }
};
scanConfig.onHideResults = function () {
    // Behavioral resets its shared state whenever the results UI is hidden.
    lastScanData = null;
    displayOrder = [];
    scanPagination = null;
    updateScanButtonState();
};

/* ── Results Table Rows ──────────────────────────────────────── */

/**
 * Build a single results table row for a finding.
 */
function createResultRow(result, index) {
    const row = document.createElement('tr');
    row.setAttribute('data-index', index);
    row.classList.add('hover-row', 'clickable-row');

    const severityClass = String(result.severity || '').toLowerCase();
    row.innerHTML = `
        <td>${window.Glyph.common.escapeHtml(result.behavior_name)}</td>
        <td>${window.Glyph.common.escapeHtml(result.category)}</td>
        <td>${window.Glyph.common.escapeHtml(result.containing_function)}</td>
        <td><span class="severity-badge ${severityClass}">${window.Glyph.common.escapeHtml(result.severity)}</span></td>
    `;

    row.addEventListener('click', () => {
        openContextModal(result);
    });
    return row;
}

/* ── Finding Detail Modal ─────────────────────────────────────── */

/**
 * Open the finding detail modal for a behavioral scan result.
 */
function openContextModal(result) {
    if (!contextModal) return;

    modalBehaviorNameEl.textContent = result.behavior_name || '';
    modalBehaviorCategoryEl.textContent = result.category || '';
    modalContainingFunctionEl.textContent = result.containing_function || '';

    const severityClass = String(result.severity || '').toLowerCase();
    modalSeverityEl.innerHTML = `<span class="severity-badge ${severityClass}">${window.Glyph.common.escapeHtml(result.severity)}</span>`;

    modalAttckEl.textContent = result.mitre_technique || '';
    modalDescriptionEl.textContent = result.description || '';

    const evidence = result.matched_evidence || [];
    modalMatchedEvidenceEl.textContent = evidence.length
        ? evidence.join('\n')
        : '(No matched evidence available)';

    const code = result.containing_function_code;
    if (code) {
        modalContainingCodeEl.textContent = code;
        containingCodeSection.classList.remove('is-hidden');
    } else {
        modalContainingCodeEl.textContent = '';
        containingCodeSection.classList.add('is-hidden');
    }

    contextModal.classList.remove('is-hidden');
}
