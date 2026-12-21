"""Shared endpoint logic for the scan endpoint modules.

The Dangerous Functions and Behavioral Scan endpoint modules are structural
twins: both expose ``/available-models``, ``/scan`` and ``/scan-results``
(GET/DELETE) endpoints that differ only in the scanner service, response
models, report repository, and a few message strings. This module holds the
genuinely-identical endpoint logic, parameterized where the two differ.

Following the dependency-injection convention established in
``scan_targets.py``, the scanner callable, response models, and repository
classes are passed as arguments. Each endpoint module keeps its own module-level
references (which the test-suite patches in the endpoint module's namespace) and
passes them to these functions from thin route wrappers, so the public API
behavior is unchanged.
"""

import json
from collections.abc import Callable
from typing import Any

from loguru import logger
from pydantic import BaseModel

from app.api.v1.endpoints.scan_targets import resolve_scan_target
from app.database.llm_result_repository import LLMResultRepository
from app.database.model_repository import ModelRepository
from app.database.models import User
from app.database.prediction_repository import PredictionRepository
from app.database.scan_report_repository_base import ScanReportRepositoryBase
from app.utils.responses import SuccessResponse, create_success_response

__all__ = [
    "available_models_endpoint",
    "delete_scan_results_endpoint",
    "get_scan_results_endpoint",
    "scan_endpoint",
    "scan_report_to_dict",
    "scan_result_to_dict",
]


# ---------------------------------------------------------------------------
# Report -> response-model conversion
# ---------------------------------------------------------------------------


def scan_result_to_dict(result: Any, result_model: type[BaseModel]) -> BaseModel:
    """Convert a scanner result dataclass to its API response model.

    The scanner dataclass and the response model share identical field names
    (the dangerous-functions and behavioral-scan result models are field-for-
    field the same shape), so the conversion is a plain field-by-field copy.

    Args:
        result: Scan result dataclass from the scanner service.
        result_model: The response model class to instantiate (e.g.
            ``ScanResultDict`` or ``BehavioralScanResultDict``).

    Returns:
        An instance of ``result_model`` suitable for JSON serialization.

    """
    return result_model(**{field: getattr(result, field) for field in result_model.model_fields})


def scan_report_to_dict(
    report: Any,
    report_model: type[BaseModel],
    result_model: type[BaseModel],
) -> BaseModel:
    """Convert a scanner report dataclass to its API response model.

    Args:
        report: Scan report dataclass from the scanner service.
        report_model: The report response model class to instantiate (e.g.
            ``ScanReportResponse`` or ``BehavioralScanReportResponse``).
        result_model: The result response model class (see
            :func:`scan_result_to_dict`).

    Returns:
        An instance of ``report_model`` suitable for JSON serialization.

    """
    results = [scan_result_to_dict(r, result_model) for r in report.results]
    return report_model(
        model_name=report.model_name,
        total_functions_scanned=report.total_functions_scanned,
        total_found=report.total_found,
        critical_count=report.critical_count,
        high_count=report.high_count,
        medium_count=report.medium_count,
        low_count=report.low_count,
        results=results,
    )


# ---------------------------------------------------------------------------
# Shared endpoint logic
# ---------------------------------------------------------------------------


async def available_models_endpoint(
    *,
    current_user: User,
    model_repository: type[ModelRepository],
    prediction_repository: type[PredictionRepository],
) -> SuccessResponse[Any]:
    """Get list of models and prediction tasks available for scanning.

    Args:
        current_user: Authenticated user.
        model_repository: Repository class with ``get_models_list_for_user``.
        prediction_repository: Repository class with
            ``get_task_names_for_user``.

    Returns:
        Success response with lists of model names and prediction task names.

    """
    # Scope to targets the current user may access (own + legacy/unowned).
    models = await model_repository.get_models_list_for_user(current_user.id)
    # Fetch only the task names the user may access; this avoids loading and
    # deserializing every prediction's functions_data BLOB.
    task_names: list[str] = sorted(await prediction_repository.get_task_names_for_user(current_user.id))

    return create_success_response(
        data={
            "models": models,
            "prediction_tasks": task_names,
        },
        message="Available targets retrieved",
    )


async def scan_endpoint(
    *,
    body: Any,
    current_user: User,
    generate_report: Any,
    report_model: type[BaseModel],
    result_model: type[BaseModel],
    report_repository: type[ScanReportRepositoryBase],
    model_repository: type[ModelRepository],
    prediction_repository: type[PredictionRepository],
    function_repository: type,
    binary_repository: type,
    noun: str,
) -> SuccessResponse[Any]:
    """Scan a model, prediction task, or binary and persist the report.

    Shared by the dangerous-functions and behavioral-scan ``/scan``
    endpoints. The scanner callable, response models, and report repository
    are injected so each module keeps its own wiring (and the test-suite's
    per-module patch targets).

    Args:
        body: Scan request model exposing ``modelName``, ``taskName`` and
            ``binaryId``.
        current_user: Authenticated user.
        generate_report: Scanner callable ``(target_name, functions_data)``
            returning a report dataclass.
        report_model: The report response model class (see
            :func:`scan_report_to_dict`).
        result_model: The result response model class (see
            :func:`scan_result_to_dict`).
        report_repository: Repository class with ``save_report``.
        model_repository: Repository class with ``get``.
        prediction_repository: Repository class with ``get_for_user``.
        function_repository: Repository class with ``get_functions``.
        binary_repository: Repository class with ``get``.
        noun: Noun used in the "Scan complete: N <noun> found" message
            (e.g. ``"dangerous functions"`` or ``"behaviors"``).

    Returns:
        Success response with the scan report.

    Raises:
        HTTPException: If none of modelName, taskName, or binaryId is
            provided, or if the specified target does not exist.

    """
    target = await resolve_scan_target(
        model_name=body.modelName,
        task_name=body.taskName,
        binary_id=body.binaryId,
        current_user=current_user,
        model_repository=model_repository,
        prediction_repository=prediction_repository,
        function_repository=function_repository,
        binary_repository=binary_repository,
    )
    target_name = target.target_name
    functions_data = target.functions_data
    report_owner_id = target.report_owner_id

    # Perform scan (empty function lists produce an empty report)
    report = generate_report(target_name, functions_data)
    report_dict = scan_report_to_dict(report, report_model, result_model).model_dump()

    # Persist the report so it can be restored when the target is re-selected.
    # A persistence failure must not fail the scan itself.
    try:
        await report_repository.save_report(report_dict, user_id=report_owner_id)
    except Exception:
        logger.exception("Failed to persist scan report for target '{}'", target_name)

    message = (
        f"No functions found for '{target_name}'"
        if not functions_data
        else f"Scan complete: {report.total_found} {noun} found"
    )
    return create_success_response(data=report_dict, message=message)


async def get_scan_results_endpoint(
    *,
    target_name: str,
    current_user: User,
    report_repository: type[ScanReportRepositoryBase],
    results_noun: str,
    taint_decoder: Callable[[Any, str], list[dict[str, Any]]] | None = None,
) -> SuccessResponse[Any]:
    """Get the last stored scan report for a target.

    Shared by the dangerous-functions and behavioral-scan ``/scan-results``
    GET endpoints. The dangerous-functions variant passes ``taint_decoder``
    so the response carries the stored taint results; the behavioral variant
    omits it.

    Args:
        target_name: Stable name of the scanned target (validated by the
            caller's ``Query`` annotation).
        current_user: Authenticated user.
        report_repository: Repository class with ``get_report``.
        results_noun: Noun used in the response messages (e.g. ``"scan
            results"`` or ``"behavioral scan results"``).
        taint_decoder: Optional callable ``(row, target_name) -> list[dict]``
            that decodes the stored taint results from the report row
            (dangerous-functions only). When provided, its result is included
            under the ``taint_results`` key.

    Returns:
        Success response with the stored scan report, or a null data payload
        when nothing has been saved yet for the target.

    """
    row = await report_repository.get_report(target_name, current_user.id)
    if row is None:
        return create_success_response(
            data=None,
            message=f"No stored {results_noun} for '{target_name}'",
        )

    try:
        results = json.loads(row.results_json) if row.results_json else []
    except (json.JSONDecodeError, TypeError):
        logger.exception("Failed to decode stored scan results for target '{}'", target_name)
        results = []

    data: dict[str, Any] = {
        "model_name": row.target_name,
        "total_functions_scanned": row.total_functions_scanned,
        "total_found": row.total_found,
        "critical_count": row.critical_count,
        "high_count": row.high_count,
        "medium_count": row.medium_count,
        "low_count": row.low_count,
        "results": results,
    }
    if taint_decoder is not None:
        data["taint_results"] = taint_decoder(row, target_name)
    data["modified_at"] = row.modified_at.isoformat()

    return create_success_response(
        data=data,
        message=f"Stored {results_noun} retrieved for '{target_name}'",
    )


async def delete_scan_results_endpoint(
    *,
    target_name: str,
    current_user: User,
    report_repository: type[ScanReportRepositoryBase],
    results_noun: str,
    llm_repository: type[LLMResultRepository] | None = None,
) -> SuccessResponse[str]:
    """Delete the stored scan report (and, optionally, LLM results) for a target.

    Shared by the dangerous-functions and behavioral-scan ``/scan-results``
    DELETE endpoints. The dangerous-functions variant passes ``llm_repository``
    so the stored LLM results are removed alongside the scan report; the
    behavioral variant omits it (behavioral scans have no LLM results).

    Args:
        target_name: Stable name of the scanned target (validated by the
            caller's ``Query`` annotation).
        current_user: Authenticated user.
        report_repository: Repository class with ``delete_for_target``.
        results_noun: Noun used in the response messages (e.g. ``"scan
            results"`` or ``"behavioral scan results"``).
        llm_repository: Optional repository class with ``delete_for_target``
            for LLM results (dangerous-functions only).

    Returns:
        Success response confirming deletion (or that nothing was stored).

    """
    report_deleted = await report_repository.delete_for_target(target_name, current_user.id)

    llm_deleted = False
    if llm_repository is not None:
        llm_deleted = await llm_repository.delete_for_target(target_name, current_user.id)

    if not report_deleted and not llm_deleted:
        return create_success_response(
            data="not_found",
            message=f"No stored {results_noun} for '{target_name}'",
        )

    # When LLM results are deleted alongside the report, name both in the
    # confirmation (dangerous-functions); otherwise just the report.
    deleted_noun = f"{results_noun} and LLM results" if llm_repository is not None else results_noun
    return create_success_response(
        data="deleted",
        message=f"Stored {deleted_noun} deleted for '{target_name}'",
    )
