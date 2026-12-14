/**
 * Glyph - Predictions Page JavaScript
 * Handles prediction viewing and deletion
 * Uses native fetch API and event delegation
 */
'use strict';

/**
 * Navigate to prediction details page
 * @param {string} id - Row ID element
 */
function goToPredictionDetailsURL(id) {
    const functionName = id.slice(0, -3);
    const taskNameElement = document.getElementById('task-name');
    const modelNameElement = document.getElementById('model-name');

    if (!taskNameElement || !modelNameElement) {
        console.error('Task name or model name element not found');
        return;
    }

    const taskName = window.Glyph.common.extractLabelValue(taskNameElement);
    const modelName = window.Glyph.common.extractLabelValue(modelNameElement);

    const url = '/getPredictionDetails?function_name=' +
        encodeURIComponent(functionName) +
        '&task_name=' + encodeURIComponent(taskName) +
        '&model_name=' + encodeURIComponent(modelName);

    if (url) {
        window.location = url;
    }
}

/**
 * Navigate to prediction details page (alternative signature)
 * @param {string} functionName - Name of the function
 * @param {string} modelName - Name of the model
 * @param {string} taskName - Name of the task
 */
window.goToPredictionDetails = function goToPredictionDetails(functionName, modelName, taskName) {
    const url = '/getPredictionDetails?function_name=' + encodeURIComponent(functionName) +
        '&task_name=' + encodeURIComponent(taskName) +
        '&model_name=' + encodeURIComponent(modelName);

    if (url) {
        window.location = url;
    }
}

/**
 * Navigate to view prediction page
 * @param {string} taskName - Name of the task
 * @param {string} modelName - Name of the model
 */
function viewPrediction(taskName, modelName) {
    const baseUrl = getBaseUrl();
    window.location = baseUrl + '/getPrediction?task_name=' +
        encodeURIComponent(taskName) + '&model_name=' + encodeURIComponent(modelName);
}

/**
 * Delete a prediction by task name (legacy single-delete)
 */
async function deletePrediction() {
    const taskNameElement = document.getElementById('task-name');
    if (!taskNameElement) {
        console.error('Task name element not found');
        Toast.error('Task name not found');
        return;
    }

    const taskToDelete = window.Glyph.common.extractLabelValue(taskNameElement);

    const confirmed = await window.Glyph.common.showConfirm({
        title: 'Delete Prediction',
        message: 'Are you sure you want to delete prediction "' + taskToDelete + '"?',
        confirmLabel: 'Delete',
        cancelLabel: 'Cancel'
    });

    if (!confirmed) return;

    try {
        const response = await window.Glyph.common.authenticatedFetch(`/api/v1/predictions/deletePrediction?task_name=${encodeURIComponent(taskToDelete)}`, {
            method: 'DELETE',
            headers: {
                'Accept': 'application/json'
            }
        });

        if (response.ok) {
            const data = await response.json();
            Toast.success(data.message || 'Prediction deleted successfully');
            setTimeout(() => {
                window.location = '/';
            }, 1000);
        } else {
            const errorData = await response.json().catch(() => ({}));
            const errorMessage = errorData.detail || errorData.message || 'Failed to delete prediction';
            Toast.error(errorMessage);
        }
    } catch (error) {
        console.error('Error deleting prediction:', error);
        Toast.error('Network error. Please try again.');
    }
}

/**
 * Delete multiple selected predictions via API
 */
async function deleteSelectedPredictions() {
    const taskNames = selectionManager.getSelected();

    if (taskNames.length === 0) {
        Toast.warning('No predictions selected');
        return;
    }

    const confirmed = await window.Glyph.common.showConfirm({
        title: 'Delete Predictions',
        message: 'Are you sure you want to delete ' + taskNames.length +
            ' prediction(s): ' + taskNames.join(', ') + '?',
        confirmLabel: 'Delete',
        cancelLabel: 'Cancel'
    });

    if (!confirmed) return;

    try {
        const queryString = taskNames.map(encodeURIComponent).join(',');
        const response = await window.Glyph.common.authenticatedFetch(
            `/api/v1/predictions/deletePredictions?task_names=${queryString}`, {
            method: 'DELETE',
            headers: {
                'Accept': 'application/json'
            }
        });

        const data = await response.json();

        if (response.ok) {
            Toast.success(data.message || 'Predictions deleted successfully');
            sessionStorage.setItem('glyph_predictions_clear_selection', '1');
            setTimeout(() => {
                window.location.reload();
            }, 1000);
        } else {
            Toast.error(data.detail?.error_message || 'Failed to delete predictions');
        }
    } catch (error) {
        console.error('Error deleting predictions:', error);
        Toast.error('Network error while deleting predictions');
    }
}

// Create selection manager instance
const selectionManager = new window.Glyph.common.SelectionManager({
    checkboxClass: '.prediction-select-checkbox',
    selectAllId: 'select-all-predictions',
    selectAllClass: '.prediction-select-all',
    deleteBtnId: 'delete-selected-predictions-btn',
    deleteBtnText: 'Delete Selected',
    storageKey: 'glyph_predictions_clear_selection',
    dataAttribute: 'taskName'
});

/**
 * Initialize synchronized scrolling for token display containers
 */
function initSyncScroll() {
    const modelTokensDiv = document.getElementById('model_tokens_div');
    const predictionTokensDiv = document.getElementById('prediction_tokens_div');

    if (!modelTokensDiv || !predictionTokensDiv) {
        return;
    }

    // Scroll model_tokens_div when prediction_tokens_div scrolls
    predictionTokensDiv.addEventListener('scroll', function() {
        modelTokensDiv.scrollTop = this.scrollTop;
    });

    // Scroll prediction_tokens_div when model_tokens_div scrolls
    modelTokensDiv.addEventListener('scroll', function() {
        predictionTokensDiv.scrollTop = this.scrollTop;
    });
}

// Initialize when DOM is ready using utility
window.Glyph.common.onDomReady(function() {
    selectionManager.clearSelectionsIfFlagged();

    // Initialize table with event delegation
    window.Glyph.common.initTableDelegation(
        '.prediction-table',
        ['goToPredictionDetailsURL'],
        null,
        {
            useRowId: true,
            checkboxSelector: selectionManager.getCheckboxSelector(),
            checkboxHandler: selectionManager.getCheckboxHandler()
        }
    );

    // Add click handler directly to table rows for predictions list page
    const clickableRows = document.querySelectorAll('.clickable-row');
    clickableRows.forEach(row => {
        // Skip rows owned by table delegation (their table declares a
        // non-empty data-click-handler); the delegated listener handles them.
        const table = row.closest('table[data-click-handler]');
        if (table && table.dataset.clickHandler) return;

        row.addEventListener('click', function(e) {
            // Don't navigate if clicking a checkbox
            const checkbox = e.target.closest('.prediction-select-checkbox, .prediction-select-all');
            if (checkbox) return;

            e.preventDefault();
            e.stopPropagation();

            const taskName = this.getAttribute('data-task-name');
            const modelName = this.getAttribute('data-model-name');

            viewPrediction(taskName, modelName);
        });

        // Keyboard handler for accessibility
        row.addEventListener('keydown', function(e) {
            if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                const taskName = this.getAttribute('data-task-name');
                const modelName = this.getAttribute('data-model-name');
                viewPrediction(taskName, modelName);
            }
        });
    });

    // Handle delete prediction button (legacy single-delete)
    const deleteBtn = document.getElementById('delete-prediction-btn');
    if (deleteBtn) {
        deleteBtn.addEventListener('click', deletePrediction);
    }

    // Initialize hover effects using CSS classes
    window.Glyph.common.initTableHoverEffects();

    // Initialize synchronized scrolling
    initSyncScroll();

    // Initialize diff highlighting on the prediction details page
    if (typeof initDiffHighlight === 'function') {
        initDiffHighlight();
    }

    // Attach delete selected button listener (avoids inline onclick which violates CSP)
    const deleteSelectedBtn = document.getElementById('delete-selected-predictions-btn');
    if (deleteSelectedBtn) {
        deleteSelectedBtn.addEventListener('click', deleteSelectedPredictions);
    }

    // Initialize pagination for predictions list page
    const predictionsPaginationEl = document.getElementById('predictions-pagination');
    if (predictionsPaginationEl) {
        const table = document.querySelector('.prediction-table');
        if (table) {
            const rows = table.querySelectorAll('tbody tr');
            if (rows.length > 0) {
                const pagination = new window.Glyph.common.Pagination({
                    tableSelector: '.prediction-table',
                    paginationSelector: '#predictions-pagination',
                    defaultPageSize: 10,
                    pageSizes: [10, 25, 50, 100],
                    storageKey: 'glyph_predictions_page_size'
                });
                pagination.init();
            } else {
                predictionsPaginationEl.style.display = 'none';
            }
        }
    }

    // Initialize pagination for prediction details page
    const predictionDetailsPaginationEl = document.getElementById('prediction-details-pagination');
    if (predictionDetailsPaginationEl) {
        const table = document.querySelector('.prediction-table');
        if (table) {
            const rows = table.querySelectorAll('tbody tr');
            if (rows.length > 0) {
                const pagination = new window.Glyph.common.Pagination({
                    tableSelector: '.prediction-table',
                    paginationSelector: '#prediction-details-pagination',
                    defaultPageSize: 10,
                    pageSizes: [10, 25, 50, 100],
                    storageKey: 'glyph_prediction_details_page_size'
                });
                pagination.init();
            } else {
                predictionDetailsPaginationEl.style.display = 'none';
            }
        }
    }
});
