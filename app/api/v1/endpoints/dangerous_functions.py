"""Dangerous function scanning endpoints for Glyph API v1.

Provides endpoints for scanning analyzed binaries for dangerous/insecure
functions and retrieving scan results with severity, CWE references,
and usage context.
"""

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from loguru import logger
from pydantic import BaseModel, Field

from app.api.v1.endpoints.scan_targets import resolve_scan_target
from app.auth.dependencies import assert_binary_owned, get_current_active_user
from app.core.rate_limiter import LLM_ANALYSIS_LIMIT, limiter
from app.database.binary_repository import BinaryRepository
from app.database.function_repository import FunctionRepository
from app.database.llm_result_repository import LLMResultRepository
from app.database.llm_user_config_repository import resolve_user_llm_config
from app.database.model_repository import ModelRepository
from app.database.models import LLMAnalysisResult, User
from app.database.prediction_repository import PredictionRepository
from app.database.scan_report_repository import ScanReportRepository
from app.services.dangerous_function_scanner import (
    ScanReport,
    ScanResult,
    generate_report,
)
from app.services.dangerous_functions_catalog import (
    get_all_entries,
    get_categories,
    get_entries_by_category,
    get_entry,
)
from app.services.llm_analysis_service import (
    LLMEndpointBlockedError,
    LLMNotConfiguredError,
    stream_findings,
    validate_llm_endpoint,
)
from app.services.taint_analysis_service import TaintAnalysisService, TaintSinkNotFoundError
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


class ScanRequest(BaseModel):
    """Request schema for initiating a dangerous function scan.

    Attributes:
        modelName: Name of the model to scan (functions stored for this model).
        taskName: Optional name of a prediction task to scan instead.
        binaryId: Optional binary id to scan directly from the library.

    """

    modelName: str | None = None
    taskName: str | None = None
    binaryId: int | None = None

    model_config = {"extra": "forbid"}


class TaintAnalysisRequest(BaseModel):
    """Request schema for taint analysis of a dangerous function finding.

    Attributes:
        binaryId: Database ID of the binary containing the sink.
        function_name: Dangerous function name from the scan finding.
        containing_function: Function that contains the dangerous call site.
            When it differs from ``function_name`` it is used as the taint
            sink; otherwise ``function_name`` itself is the sink.

    """

    binaryId: int
    function_name: str
    containing_function: str | None = None

    model_config = {"extra": "forbid"}


class TaintBatchFinding(BaseModel):
    """A single scan finding for batch taint analysis.

    Attributes:
        function_name: Dangerous function name from the scan finding.
        containing_function: Function that contains the dangerous call site.
            When it differs from ``function_name`` it is used as the taint
            sink; otherwise ``function_name`` itself is the sink.

    """

    function_name: str
    containing_function: str | None = None

    model_config = {"extra": "forbid"}


class TaintBatchAnalysisRequest(BaseModel):
    """Request schema for batch taint analysis of scan findings.

    Attributes:
        binaryId: Database ID of the binary the findings belong to.
        findings: Scan findings to analyze (one per results-table row).

    """

    binaryId: int
    findings: list[TaintBatchFinding] = Field(min_length=1, max_length=1000)

    model_config = {"extra": "forbid"}


class ScanResultDict(BaseModel):
    """Single scan result for API response.

    Attributes:
        function_name: Dangerous function name found.
        containing_function: Function that contains or is the dangerous function.
        entrypoint: Memory offset/address.
        category: Vulnerability category.
        severity: Risk level.
        cwe: CWE identifier.
        description: Why this function is dangerous.
        safe_alternative: Recommended replacement.
        usage_context: Decompiled code lines showing usage.
        containing_function_code: Full decompiled code of the containing function.

    """

    function_name: str
    containing_function: str
    entrypoint: str
    category: str
    severity: str
    cwe: str
    description: str
    safe_alternative: str
    usage_context: list[str] = []
    containing_function_code: str = ""


class ScanReportResponse(BaseModel):
    """Aggregated scan report for API response.

    Attributes:
        model_name: Name of the model/binary scanned.
        total_functions_scanned: Total functions analyzed.
        total_found: Total dangerous function matches.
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
    results: list[ScanResultDict] = []
    taint_results: list[dict[str, Any]] = []


class LLMAnalysisRequest(BaseModel):
    """Request schema for triggering LLM analysis of scan findings.

    Attributes:
        target_name: Stable name of the scanned target the findings belong to.
        save: Whether to persist the results to the database (default true).
        findings: Scanner findings to analyze, as obtained from a prior scan.

    """

    target_name: str = Field(min_length=1, max_length=256)
    save: bool = True
    findings: list[ScanResultDict] = Field(min_length=1, max_length=1000)


class CatalogEntryDict(BaseModel):
    """Catalog entry for API response.

    Attributes:
        name: Function name.
        category: Vulnerability category.
        severity: Risk level.
        cwe: CWE identifier.
        description: Why this function is dangerous.
        safe_alternative: Recommended replacement.

    """

    name: str
    category: str
    severity: str
    cwe: str
    description: str
    safe_alternative: str


# ---------------------------------------------------------------------------
# Helper functions
# ---------------------------------------------------------------------------


def _scan_result_to_dict(result: ScanResult) -> ScanResultDict:
    """Convert a ScanResult dataclass to a ScanResultDict model.

    Args:
        result: Scan result from the scanner service.

    Returns:
        ScanResultDict suitable for JSON serialization.

    """
    return ScanResultDict(
        function_name=result.function_name,
        containing_function=result.containing_function,
        entrypoint=result.entrypoint,
        category=result.category,
        severity=result.severity,
        cwe=result.cwe,
        description=result.description,
        safe_alternative=result.safe_alternative,
        usage_context=result.usage_context,
        containing_function_code=result.containing_function_code,
    )


def _scan_report_to_dict(report: ScanReport) -> ScanReportResponse:
    """Convert a ScanReport dataclass to a ScanReportResponse model.

    Args:
        report: Scan report from the scanner service.

    Returns:
        ScanReportResponse suitable for JSON serialization.

    """
    results = [_scan_result_to_dict(r) for r in report.results]
    return ScanReportResponse(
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
# Endpoints
# ---------------------------------------------------------------------------


@router.get("/catalog")
async def get_catalog(
    request: Request,
    category: Annotated[str | None, Query(description="Filter by category")] = None,
) -> SuccessResponse[Any]:
    """Get the dangerous function catalog.

    Returns all known dangerous functions or filters by category.

    Args:
        request: FastAPI request object.
        category: Optional category filter (e.g., "Buffer Overflow").

    Returns:
        Success response with catalog entries.

    """
    entries = get_entries_by_category(category) if category else get_all_entries()

    catalog = [
        CatalogEntryDict(
            name=e.name,
            category=e.category,
            severity=e.severity,
            cwe=e.cwe,
            description=e.description,
            safe_alternative=e.safe_alternative,
        )
        for e in entries
    ]

    return create_success_response(
        data={"categories": get_categories(), "entries": catalog},
        message="Catalog retrieved successfully",
    )


@router.get("/catalog/{function_name}")
async def get_catalog_entry(
    request: Request,
    function_name: str,
) -> SuccessResponse[Any] | ErrorResponse:
    """Get a specific dangerous function catalog entry.

    Args:
        request: FastAPI request object.
        function_name: Name of the function to look up.

    Returns:
        Success response with the catalog entry or error response if not found.

    """
    entry = get_entry(function_name)
    if entry is None:
        return create_error_response(
            error_code="CATALOG_NOT_FOUND",
            error_message=f"Function '{function_name}' not found in catalog",
        )

    return create_success_response(
        data=CatalogEntryDict(
            name=entry.name,
            category=entry.category,
            severity=entry.severity,
            cwe=entry.cwe,
            description=entry.description,
            safe_alternative=entry.safe_alternative,
        ).model_dump(),
        message=f"Catalog entry for '{function_name}' retrieved",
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
    # Scope to targets the current user may access (own + legacy/unowned).
    models = await ModelRepository.get_models_list_for_user(current_user.id)
    # Fetch only the task names the user may access; this avoids loading and
    # deserializing every prediction's functions_data BLOB.
    task_names: list[str] = sorted(await PredictionRepository.get_task_names_for_user(current_user.id))

    return create_success_response(
        data={
            "models": models,
            "prediction_tasks": task_names,
        },
        message="Available targets retrieved",
    )


@router.post("/scan")
async def scan_dangerous_functions(
    request: Request,
    body: ScanRequest,
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> SuccessResponse[Any]:
    """Scan a model, prediction task, or binary for dangerous functions.

    Analyzes all functions stored for the specified model, prediction task,
    or binary against the dangerous function catalog and returns a report
    with matches, severity levels, and usage context.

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
    target = await resolve_scan_target(
        model_name=body.modelName,
        task_name=body.taskName,
        binary_id=body.binaryId,
        current_user=current_user,
        model_repository=ModelRepository,
        prediction_repository=PredictionRepository,
        function_repository=FunctionRepository,
        binary_repository=BinaryRepository,
    )
    target_name = target.target_name
    functions_data = target.functions_data
    report_owner_id = target.report_owner_id

    # Perform scan (empty function lists produce an empty report)
    report = generate_report(target_name, functions_data)
    report_dict = _scan_report_to_dict(report).model_dump()

    # Persist the report so it can be restored when the target is re-selected.
    # A persistence failure must not fail the scan itself.
    try:
        await ScanReportRepository.save_report(report_dict, user_id=report_owner_id)
    except Exception:
        logger.exception("Failed to persist scan report for target '{}'", target_name)

    message = (
        f"No functions found for '{target_name}'"
        if not functions_data
        else f"Scan complete: {report.total_found} dangerous functions found"
    )
    return create_success_response(data=report_dict, message=message)


@router.post(
    "/taint-analysis",
    summary="Run taint analysis for a dangerous function finding",
    description=(
        "Statically trace which functions in the scanned binary can reach the "
        "dangerous-function call site (the sink). The sink is the in-binary "
        "function that calls the dangerous function. Returns entry points and "
        "input-receiving functions that can reach the sink, plus enumerated "
        "taint paths. This is a call-graph reachability approximation, not "
        "intra-procedural data-flow tracking."
    ),
)
async def run_taint_analysis(
    request: Request,
    body: TaintAnalysisRequest,
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> SuccessResponse[Any]:
    """Run taint analysis for a dangerous function finding.

    Resolves the taint sink from the finding (the in-binary function that
    calls the dangerous function), then performs a backward reachability
    traversal over the binary's call graph to identify entry points and
    input-receiving functions that can reach the sink.

    Args:
        request: FastAPI request object.
        body: Taint analysis request with binaryId, function_name, and
            optional containing_function.
        current_user: Authenticated user.

    Returns:
        Success response with the taint report.

    Raises:
        HTTPException: If the binary does not exist (404), the user does not
            own the binary (403), or the resolved sink is not a function of
            the binary (404).

    """
    binary = await BinaryRepository.get(binary_id=body.binaryId)
    if binary is None:
        raise HTTPException(
            status_code=404,
            detail=f"Binary {body.binaryId} not found",
        )

    assert_binary_owned(binary, current_user)

    try:
        report = await TaintAnalysisService.analyze(
            binary_id=body.binaryId,
            function_name=body.function_name,
            containing_function=body.containing_function,
        )
    except TaintSinkNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail=f"Sink function '{exc.sink_function}' not found in binary {body.binaryId}",
        ) from exc

    return create_success_response(
        data=report.to_dict(),
        message=(
            f"Taint analysis complete: {report.total_tainted_callers} "
            f"potentially tainted callers of sink '{report.sink_function}'"
        ),
    )


@router.post(
    "/taint-analysis/batch",
    summary="Run taint analysis for all findings of a scanned binary",
    description=(
        "Runs a single batch taint analysis pass over many scan findings of one "
        "binary. The binary's call graph is built once and the backward "
        "reachability traversal runs once per distinct sink, so findings that "
        "share a sink do not repeat the work. Each finding result carries a "
        "`user_impacted` flag: true when an entry point or an input-receiving "
        "function can reach the sink. Findings whose sink is not a function of "
        "the binary are reported with status 'error' instead of failing the "
        "whole batch."
    ),
)
async def run_taint_analysis_batch(
    request: Request,
    body: TaintBatchAnalysisRequest,
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> SuccessResponse[Any]:
    """Run taint analysis for many scan findings of one binary.

    Args:
        request: FastAPI request object.
        body: Batch taint analysis request with binaryId and findings.
        current_user: Authenticated user.

    Returns:
        Success response with one result per finding plus a summary.

    Raises:
        HTTPException: If the binary does not exist (404) or the user does
            not own the binary (403).

    """
    binary = await BinaryRepository.get(binary_id=body.binaryId)
    if binary is None:
        raise HTTPException(
            status_code=404,
            detail=f"Binary {body.binaryId} not found",
        )

    assert_binary_owned(binary, current_user)

    findings = [f.model_dump() for f in body.findings]
    results = await TaintAnalysisService.analyze_many(binary_id=body.binaryId, findings=findings)

    succeeded = sum(1 for r in results if r["status"] == "success")
    failed = len(results) - succeeded
    user_impacted = sum(1 for r in results if r["user_impacted"])

    # Persist the batch results on the target's stored scan report so the
    # checkboxes survive a page reload. A persistence failure must not fail
    # the analysis itself (same policy as scan report persistence).
    try:
        await ScanReportRepository.update_taint_results(
            target_name=binary.name,
            taint_results=results,
            user_id=binary.uploaded_by,
        )
    except Exception:
        logger.exception("Failed to persist taint results for binary {}", body.binaryId)

    return create_success_response(
        data={
            "binary_id": body.binaryId,
            "findings": results,
            "summary": {
                "total": len(results),
                "succeeded": succeeded,
                "failed": failed,
                "user_impacted_count": user_impacted,
            },
        },
        message=(
            f"Batch taint analysis complete: {succeeded}/{len(results)} succeeded, "
            f"{user_impacted} sink(s) reachable from user input"
        ),
    )


@router.get(
    "/scan-results",
    summary="Retrieve the last stored scan report for a target",
    description=(
        "Return the most recent dangerous function scan report previously persisted "
        "for the given target name. The data payload is null when the target has "
        "never been scanned."
    ),
)
async def get_scan_results(
    request: Request,
    target_name: Annotated[str, Query(min_length=1, max_length=256, description="Name of the scanned target")],
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> SuccessResponse[Any]:
    """Get the last stored scan report for a target.

    Args:
        request: FastAPI request object.
        target_name: Stable name of the scanned target.
        current_user: Authenticated user.

    Returns:
        Success response with the stored scan report, or a null data payload
        when nothing has been saved yet for the target.

    """
    row = await ScanReportRepository.get_report(target_name, current_user.id)
    if row is None:
        return create_success_response(
            data=None,
            message=f"No stored scan results for '{target_name}'",
        )

    try:
        results = json.loads(row.results_json) if row.results_json else []
    except (json.JSONDecodeError, TypeError):
        logger.exception("Failed to decode stored scan results for target '{}'", target_name)
        results = []

    taint_results: list[dict[str, Any]] = []
    raw_taint = getattr(row, "taint_json", None)
    if raw_taint:
        try:
            taint_results = json.loads(raw_taint)
        except (json.JSONDecodeError, TypeError):
            logger.exception("Failed to decode stored taint results for target '{}'", target_name)
            taint_results = []

    return create_success_response(
        data={
            "model_name": row.target_name,
            "total_functions_scanned": row.total_functions_scanned,
            "total_found": row.total_found,
            "critical_count": row.critical_count,
            "high_count": row.high_count,
            "medium_count": row.medium_count,
            "low_count": row.low_count,
            "results": results,
            "taint_results": taint_results,
            "modified_at": row.modified_at.isoformat(),
        },
        message=f"Stored scan results retrieved for '{target_name}'",
    )


@router.delete(
    "/scan-results",
    summary="Delete the stored scan report and LLM results for a target",
    description=(
        "Remove the persisted dangerous function scan report and the stored "
        "LLM analysis results for the given target name. Use DELETE "
        "/llm-results to remove only the LLM results while keeping the scan "
        "report."
    ),
)
async def delete_scan_results(
    request: Request,
    target_name: Annotated[str, Query(min_length=1, max_length=256, description="Name of the scanned target")],
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> SuccessResponse[str]:
    """Delete the stored scan report and LLM results for a target.

    The persisted scan report is removed together with any stored LLM
    analysis results for the target, so a "Delete" clears both the scan and
    the LLM results. To remove only the LLM results while keeping the scan
    report, use DELETE /llm-results.

    Args:
        request: FastAPI request object.
        target_name: Stable name of the scanned target.
        current_user: Authenticated user.

    Returns:
        Success response confirming deletion (or that nothing was stored).

    """
    report_deleted = await ScanReportRepository.delete_for_target(target_name, current_user.id)
    llm_deleted = await LLMResultRepository.delete_for_target(target_name, current_user.id)

    if not report_deleted and not llm_deleted:
        return create_success_response(data="not_found", message=f"No stored scan results for '{target_name}'")

    return create_success_response(
        data="deleted",
        message=f"Stored scan results and LLM results deleted for '{target_name}'",
    )


@router.delete(
    "/llm-results",
    summary="Delete the stored LLM analysis results for a target",
    description=(
        "Remove the persisted LLM analysis results for the given target name. "
        "The stored scan report is not affected; use DELETE /scan-results "
        "to remove that."
    ),
)
async def delete_llm_results(
    request: Request,
    target_name: Annotated[str, Query(min_length=1, max_length=256, description="Name of the scanned target")],
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> SuccessResponse[str]:
    """Delete the stored LLM analysis results for a target.

    Only the persisted LLM analysis rows are removed; the stored scan
    report for the target is kept (delete it via DELETE /scan-results).

    Args:
        request: FastAPI request object.
        target_name: Stable name of the scanned target.
        current_user: Authenticated user.

    Returns:
        Success response confirming deletion (or that nothing was stored).

    """
    deleted = await LLMResultRepository.delete_for_target(target_name, current_user.id)

    if not deleted:
        return create_success_response(data="not_found", message=f"No stored LLM results for '{target_name}'")

    return create_success_response(data="deleted", message=f"Stored LLM results deleted for '{target_name}'")


@router.post(
    "/llm-analysis",
    summary="Analyze scan findings with the configured LLM endpoint",
    description=(
        "Send scanner findings to the user-configured OpenAI-compatible chat completions "
        "endpoint for analysis. Results are streamed back as a Server-Sent Events "
        "(text/event-stream) body: one `result` event per finding, emitted as soon "
        "as that finding's analysis completes, followed by a final `done` event "
        "with summary counts. Results are persisted to the database by default."
    ),
)
@limiter.limit(LLM_ANALYSIS_LIMIT)  # pyright: ignore[reportUnknownMemberType, reportUntypedFunctionDecorator]
async def analyze_dangerous_functions(
    request: Request,
    body: LLMAnalysisRequest,
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> StreamingResponse:
    """Send scan findings to the configured LLM endpoint for analysis.

    The client supplies findings it already obtained from a scan; no re-scan
    is performed. The response is a Server-Sent Events stream: each finding
    produces a `result` event (keyed by the finding's zero-based index) as
    soon as its analysis completes, so clients can render results
    incrementally instead of waiting for the whole batch. A final `done`
    event carries the summary counts. When save is true (the default), each
    result is upserted to the database as it completes; a persistence
    failure is reported via saved=false in the `done` event but does not
    fail the request.

    Args:
        request: FastAPI request object (used for rate limiting).
        body: Analysis request with target name, save flag, and findings.
        current_user: Authenticated user.

    Returns:
        StreamingResponse with the SSE event stream.

    Raises:
        HTTPException: 404 SCAN_NOT_FOUND when no stored scan report exists
            for the target (or it is not accessible to the user).
        HTTPException: 503 LLM_NOT_CONFIGURED when the LLM endpoint is
            disabled or cannot be built from the current configuration.
        HTTPException: 503 LLM_ENDPOINT_BLOCKED when the SSRF guard rejects
            the configured endpoint URL.

    """
    # Integrity + authorization: the target must have a stored scan report that
    # the current user may access. This guarantees the findings were produced by
    # a real scan of a target the user owns (rather than an arbitrary name).
    report = await ScanReportRepository.get_report(body.target_name, current_user.id)
    if report is None:
        raise HTTPException(
            status_code=404,
            detail=create_error_response(
                error_code="SCAN_NOT_FOUND",
                error_message=f"No scan results found for target '{body.target_name}'. Run a scan first.",
            ).model_dump(),
        )
    report_owner_id = report.user_id

    llm = await resolve_user_llm_config(current_user.id)
    try:
        # Fail fast before the response (and its headers) is created, so a
        # disabled LLM or an SSRF-blocked endpoint is reported as a proper 503
        # instead of a broken (empty) stream.
        await validate_llm_endpoint(llm)
        stream = stream_findings(llm, [f.model_dump() for f in body.findings])
    except LLMNotConfiguredError as exc:
        logger.warning("LLM analysis rejected: {}", exc)
        raise HTTPException(
            status_code=503,
            detail=create_error_response(
                error_code="LLM_NOT_CONFIGURED",
                error_message=str(exc),
            ).model_dump(),
        ) from exc
    except LLMEndpointBlockedError as exc:
        logger.warning("LLM analysis rejected (SSRF guard): {}", exc)
        raise HTTPException(
            status_code=503,
            detail=create_error_response(
                error_code="LLM_ENDPOINT_BLOCKED",
                error_message=str(exc),
            ).model_dump(),
        ) from exc

    user_id = report_owner_id
    save = body.save
    target_name = body.target_name
    findings = body.findings

    async def event_stream() -> AsyncIterator[str]:
        total = len(findings)
        succeeded = 0
        failed = 0
        saved = False
        try:
            # Iterate the analysis stream so each result is forwarded the
            # moment its underlying LLM request completes.
            async for index, analysis in stream:
                if await request.is_disconnected():
                    logger.info("LLM analysis stream aborted: client disconnected (target '{}')", target_name)
                    return
                if analysis.status == "success":
                    succeeded += 1
                else:
                    failed += 1

                if save:
                    try:
                        await LLMResultRepository.upsert_one(
                            target_name,
                            LLMAnalysisResult(
                                function_name=findings[index].function_name,
                                containing_function=findings[index].containing_function,
                                entrypoint=findings[index].entrypoint,
                                status=analysis.status,
                                analysis=analysis.analysis,
                                error=analysis.error,
                                model_name=analysis.model,
                                elapsed_ms=analysis.elapsed_ms,
                                is_vulnerability=analysis.is_vulnerability,
                                confidence=analysis.confidence,
                                verdict=analysis.verdict or "",
                            ),
                            user_id=user_id,
                        )
                        saved = True
                    except Exception:
                        logger.exception("Failed to save LLM analysis result for target '{}'", target_name)

                event = {
                    "index": index,
                    "status": analysis.status,
                    "analysis": analysis.analysis,
                    "error": analysis.error,
                    "model": analysis.model,
                    "elapsed_ms": analysis.elapsed_ms,
                    "is_vulnerability": analysis.is_vulnerability,
                    "confidence": analysis.confidence,
                    "verdict": analysis.verdict,
                }
                yield f"event: result\ndata: {json.dumps(event)}\n\n"
        except asyncio.CancelledError:
            # Client disconnected: stop the stream without emitting `done`.
            return
        finally:
            # Close the analysis stream so any in-flight LLM requests are
            # cancelled when the stream ends early (client disconnect).
            await stream.aclose()

        yield (
            "event: done\n"
            f"data: {json.dumps({'target_name': target_name, 'total': total, 'succeeded': succeeded, 'failed': failed, 'saved': saved})}\n\n"
        )

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@router.get(
    "/llm-results",
    summary="Retrieve stored LLM analysis results for a target",
    description="Return the persisted LLM analysis results previously saved for a scanned target.",
)
async def get_llm_results(
    request: Request,
    target_name: Annotated[str, Query(min_length=1, max_length=256, description="Name of the scanned target")],
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> SuccessResponse[dict[str, Any]]:
    """Get the stored LLM analysis results for a scanned target.

    Args:
        request: FastAPI request object.
        target_name: Stable name of the scanned target.
        current_user: Authenticated user.

    Returns:
        Success response with the stored results (an empty list is a valid
        success when nothing has been saved yet).

    """
    rows = await LLMResultRepository.get_for_target(target_name, current_user.id)

    results = [
        {
            "function_name": row.function_name,
            "containing_function": row.containing_function,
            "entrypoint": row.entrypoint,
            "status": row.status,
            "analysis": row.analysis,
            "error": row.error,
            "model_name": row.model_name,
            "elapsed_ms": row.elapsed_ms,
            "is_vulnerability": row.is_vulnerability,
            "confidence": row.confidence or "",
            "verdict": row.verdict or "",
            "modified_at": row.modified_at.isoformat(),
        }
        for row in rows
    ]

    return create_success_response(
        data={"target_name": target_name, "count": len(results), "results": results},
        message=f"LLM results retrieved for '{target_name}'",
    )
