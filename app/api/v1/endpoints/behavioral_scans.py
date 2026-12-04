"""Behavioral scan endpoints for Glyph API v1.

Provides endpoints for scanning analyzed binaries for malware-associated
behaviors and retrieving scan results with severity, behavior categories,
and matched evidence.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel

from app.api.v1.endpoints.scan_endpoint_base import (
    available_models_endpoint,
    delete_scan_results_endpoint,
    get_scan_results_endpoint,
    scan_endpoint,
)
from app.auth.dependencies import get_current_active_user
from app.database.behavioral_scan_report_repository import BehavioralScanReportRepository
from app.database.binary_repository import BinaryRepository
from app.database.function_repository import FunctionRepository
from app.database.model_repository import ModelRepository
from app.database.models import User
from app.database.prediction_repository import PredictionRepository
from app.services.behavioral_scanner import generate_report
from app.services.behavioral_signatures_catalog import (
    get_all_entries,
    get_categories,
    get_entries_by_category,
    get_entry,
)
from app.utils.responses import (
    ErrorResponse,
    SuccessResponse,
    create_error_response,
    create_success_response,
)

router = APIRouter()


# ---------------------------------------------------------------------------
# Request / Response schemas
# ---------------------------------------------------------------------------


class BehavioralScanRequest(BaseModel):
    """Request schema for initiating a behavioral scan.

    Attributes:
        modelName: Name of the model to scan (functions stored for this model).
        taskName: Optional name of a prediction task to scan instead.
        binaryId: Optional binary id to scan directly from the library.

    """

    modelName: str | None = None
    taskName: str | None = None
    binaryId: int | None = None

    model_config = {"extra": "forbid"}


class BehavioralScanResultDict(BaseModel):
    """Single behavioral scan result for API response.

    Attributes:
        signature_id: Stable id of the matched signature.
        behavior_name: Human-readable behavior name.
        category: Behavior category.
        severity: Risk level.
        detection_method: How the signature was detected.
        containing_function: Function exhibiting the behavior.
        entrypoint: Memory offset/address.
        mitre_technique: Optional MITRE ATT&CK technique id.
        description: What the behavior means.
        matched_evidence: Decompiled statements that triggered the signature.
        containing_function_code: Full decompiled code of the containing function.

    """

    signature_id: str
    behavior_name: str
    category: str
    severity: str
    detection_method: str
    containing_function: str
    entrypoint: str
    mitre_technique: str
    description: str
    matched_evidence: list[str] = []
    containing_function_code: str = ""


class BehavioralScanReportResponse(BaseModel):
    """Aggregated behavioral scan report for API response.

    Attributes:
        model_name: Name of the model/binary scanned.
        total_functions_scanned: Total functions analyzed.
        total_found: Total behavioral matches.
        critical_count: Critical severity count.
        high_count: High severity count.
        medium_count: Medium severity count.
        low_count: Low severity count.
        results: Individual scan results.

    """

    model_name: str
    total_functions_scanned: int
    total_found: int
    critical_count: int
    high_count: int
    medium_count: int
    low_count: int
    results: list[BehavioralScanResultDict] = []


class SignatureEntryDict(BaseModel):
    """Behavioral signature catalog entry for API response.

    Attributes:
        signature_id: Stable id of the signature.
        name: Human-readable behavior name.
        category: Behavior category.
        severity: Risk level.
        detection_method: How the signature is detected.
        patterns: Patterns to match, interpreted per detection method.
        description: What the behavior means and why it matters.
        mitre_technique: Optional MITRE ATT&CK technique id.

    """

    signature_id: str
    name: str
    category: str
    severity: str
    detection_method: str
    patterns: list[str]
    description: str
    mitre_technique: str


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.get("/catalog")
async def get_catalog(
    request: Request,
    category: Annotated[str | None, Query(description="Filter by category")] = None,
) -> SuccessResponse[Any]:
    """Get the behavioral signature catalog.

    Returns all known behavioral signatures or filters by category.

    Args:
        request: FastAPI request object.
        category: Optional category filter (e.g., "Anti-Debugging").

    Returns:
        Success response with catalog entries.

    """
    entries = get_entries_by_category(category) if category else get_all_entries()

    catalog = [
        SignatureEntryDict(
            signature_id=e.signature_id,
            name=e.name,
            category=e.category,
            severity=e.severity,
            detection_method=e.detection_method,
            patterns=list(e.patterns),
            description=e.description,
            mitre_technique=e.mitre_technique,
        )
        for e in entries
    ]

    return create_success_response(
        data={"categories": get_categories(), "entries": catalog},
        message="Catalog retrieved successfully",
    )


@router.get("/catalog/{signature_id}")
async def get_catalog_entry(
    request: Request,
    signature_id: str,
) -> SuccessResponse[Any] | ErrorResponse:
    """Get a specific behavioral signature catalog entry.

    Args:
        request: FastAPI request object.
        signature_id: Stable signature id (e.g., "BEHAV-001") or behavior name.

    Returns:
        Success response with the catalog entry or error response if not found.

    """
    entry = get_entry(signature_id)
    if entry is None:
        return create_error_response(
            error_code="CATALOG_NOT_FOUND",
            error_message=f"Signature '{signature_id}' not found in catalog",
        )

    return create_success_response(
        data=SignatureEntryDict(
            signature_id=entry.signature_id,
            name=entry.name,
            category=entry.category,
            severity=entry.severity,
            detection_method=entry.detection_method,
            patterns=list(entry.patterns),
            description=entry.description,
            mitre_technique=entry.mitre_technique,
        ).model_dump(),
        message=f"Catalog entry for '{signature_id}' retrieved",
    )


@router.get("/available-models")
async def get_available_models(
    request: Request,
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> SuccessResponse[Any]:
    """Get list of models and prediction tasks available for scanning.

    Returns:
        Success response with lists of model names and prediction task names.

    """
    return await available_models_endpoint(
        current_user=current_user,
        model_repository=ModelRepository,
        prediction_repository=PredictionRepository,
    )


@router.post("/scan")
async def scan_behavioral(
    request: Request,
    body: BehavioralScanRequest,
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> SuccessResponse[Any]:
    """Scan a model, prediction task, or binary for malware-associated behaviors.

    Analyzes all functions stored for the specified model, prediction task,
    or binary against the behavioral signature catalog and returns a report
    with matches, severity levels, and matched evidence.

    Args:
        request: FastAPI request object.
        body: Scan request with modelName, taskName, or binaryId.
        current_user: Authenticated user.

    Returns:
        Success response with scan report.

    Raises:
        HTTPException: If none of modelName, taskName, or binaryId is provided,
            or if the specified target does not exist.

    """
    return await scan_endpoint(
        body=body,
        current_user=current_user,
        generate_report=generate_report,
        report_model=BehavioralScanReportResponse,
        result_model=BehavioralScanResultDict,
        report_repository=BehavioralScanReportRepository,
        model_repository=ModelRepository,
        prediction_repository=PredictionRepository,
        function_repository=FunctionRepository,
        binary_repository=BinaryRepository,
        noun="behaviors",
    )


@router.get(
    "/scan-results",
    summary="Retrieve the last stored behavioral scan report for a target",
    description=(
        "Return the most recent behavioral scan report previously persisted "
        "for the given target name. The data payload is null when the target has "
        "never been scanned."
    ),
)
async def get_scan_results(
    request: Request,
    target_name: Annotated[str, Query(min_length=1, max_length=256, description="Name of the scanned target")],
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> SuccessResponse[Any]:
    """Get the last stored behavioral scan report for a target.

    Args:
        request: FastAPI request object.
        target_name: Stable name of the scanned target.
        current_user: Authenticated user.

    Returns:
        Success response with the stored scan report, or a null data payload
        when nothing has been saved yet for the target.

    """
    return await get_scan_results_endpoint(
        target_name=target_name,
        current_user=current_user,
        report_repository=BehavioralScanReportRepository,
        results_noun="behavioral scan results",
    )


@router.delete(
    "/scan-results",
    summary="Delete the stored behavioral scan report for a target",
    description=(
        "Remove the persisted behavioral scan report for the given target name."
    ),
)
async def delete_scan_results(
    request: Request,
    target_name: Annotated[str, Query(min_length=1, max_length=256, description="Name of the scanned target")],
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> SuccessResponse[str]:
    """Delete the stored behavioral scan report for a target.

    Args:
        request: FastAPI request object.
        target_name: Stable name of the scanned target.
        current_user: Authenticated user.

    Returns:
        Success response confirming deletion (or that nothing was stored).

    """
    return await delete_scan_results_endpoint(
        target_name=target_name,
        current_user=current_user,
        report_repository=BehavioralScanReportRepository,
        results_noun="behavioral scan results",
    )
