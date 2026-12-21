"""Prediction endpoints for Glyph API v1.

Provides endpoints for submitting prediction requests, retrieving
prediction results, and managing prediction tasks.

Pure JSON API endpoints -- HTML responses are handled by web endpoints
in app/web/endpoints/web.py.
"""

from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from loguru import logger
from markupsafe import escape
from pydantic import BaseModel

from app.api.types import FunctionName, ModelName, TaskName
from app.auth.dependencies import assert_owned, get_current_active_user
from app.database.function_repository import FunctionRepository
from app.database.model_repository import ModelRepository
from app.database.models import User
from app.database.prediction_repository import PredictionRepository
from app.processing.task_management import TaskManager
from app.services.prediction_service import PredictionService
from app.services.request_handler import PredictionRequest
from app.utils.common import MODEL_FUNCTION_NOT_FOUND_PLACEHOLDER, format_code
from app.utils.logging_utils import catch_http_exception
from app.utils.request_context import (
    CapturedContext,
    capture_request_context,
    clear_request_context,
    restore_request_context,
)
from app.utils.responses import (
    PaginatedResponse,
    SuccessResponse,
    create_error_response,
    create_paginated_response,
    create_success_response,
)

router = APIRouter()


class PredictTokensRequest(BaseModel):
    """Request schema for submitting a prediction task.

    Attributes:
        modelName: Name of the trained model to use for prediction.
        taskName: Name of the task (binary) to predict on.
        uuid: Optional custom UUID for the prediction task.

    """

    modelName: str
    taskName: str
    uuid: str | None = None

    model_config = {"extra": "forbid"}


async def _execute_prediction(
    prediction_request: PredictionRequest,
    captured_ctx: CapturedContext | None = None,
) -> None:
    """Execute the prediction pipeline and persist results.

    Runs tokenization, filtering, feature extraction, and prediction
    steps using the ProcessingPipeline framework, then saves the
    predictions to the database.

    Args:
        prediction_request: The prediction request containing functions to analyze.
        captured_ctx: Captured request context for logging propagation.

    """
    if captured_ctx is not None:
        restore_request_context(captured_ctx, override_task_id=prediction_request.uuid)

    from app.processing.pipeline import PipelineContext
    from app.processing.pipeline_configs import ML_PREDICTION_ONLY_PIPELINE

    functions = prediction_request.get_functions()

    context = PipelineContext(
        uuid=prediction_request.uuid,
        binary_path="",
        pipeline_type="ml_prediction",
        metadata={
            "model_name": prediction_request.model_name,
            "task_name": prediction_request.task_name,
        },
    )

    context.set("functions", functions)

    result = await ML_PREDICTION_ONLY_PIPELINE.execute(context)

    if result.error:
        raise RuntimeError(result.error)

    # Persist prediction results to the database
    predictions = result.get("predictions")
    if predictions:
        await PredictionService.save_prediction_functions(
            prediction_request,
            predictions,
            prediction_probabilities=result.get("prediction_probabilities"),
        )
        logger.info(
            "Prediction task completed and saved: {} ({} predictions)",
            prediction_request.uuid,
            len(predictions),
        )
    else:
        logger.warning(
            "Prediction task completed but no predictions to save: {}",
            prediction_request.uuid,
        )


async def _run_prediction_task(
    prediction_request: PredictionRequest,
    captured_ctx: CapturedContext | None = None,
) -> None:
    """Execute the prediction pipeline for a given request.

    Runs tokenization, filtering, feature extraction, and prediction
    steps using the ProcessingPipeline framework, then persists the
    results to the database.

    Args:
        prediction_request: The prediction request containing functions to analyze.
        captured_ctx: Captured request context for logging propagation.

    """
    try:
        await _execute_prediction(prediction_request, captured_ctx)
    except Exception:
        logger.exception("Prediction task failed: {}", prediction_request.uuid)
        raise
    finally:
        clear_request_context()


@router.post(
    "/predict",
    status_code=201,
    summary="Create a prediction task",
    description="Run a prediction on a binary using a trained ML model. Queues the prediction as a background task.",
)
@catch_http_exception(status_code=400, error_code="PREDICTION_ERROR")
async def predict_tokens(
    background_tasks: BackgroundTasks,
    request_values: PredictTokensRequest,
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> SuccessResponse[dict[str, Any]]:
    """Run a prediction on a binary using a trained ML model."""
    model_name = request_values.modelName
    uuid = request_values.uuid or TaskManager().get_uuid()
    data = request_values.model_dump()
    task_name = data.get("taskName", "")

    if not task_name or not task_name.strip():
        raise HTTPException(
            status_code=400,
            detail=create_error_response(
                error_code="TASK_NAME_REQUIRED",
                error_message="taskName is required for predictions",
            ).model_dump(),
        )
    task_name = task_name.strip()

    # Verify the model exists and belongs to the caller before queuing anything.
    # A 404 (not 403) is returned for other users' models so existence is not
    # leaked, matching the /scan and /execute conventions.
    model_row = await ModelRepository.get(model_name)
    if model_row is None:
        raise HTTPException(
            status_code=404,
            detail=create_error_response(
                error_code="MODEL_NOT_FOUND",
                error_message=f"Model '{model_name}' not found",
            ).model_dump(),
        )
    assert_owned(model_row, current_user, "model")

    # Uniqueness is scoped to the caller: a name owned by another user is not
    # a conflict, so users may share a task name.
    if await PredictionService.check_task_name_unique(task_name, current_user.id):
        raise HTTPException(
            status_code=409,
            detail=create_error_response(
                error_code="TASK_NAME_EXISTS",
                error_message=f"Task name '{task_name}' already exists for your account.",
            ).model_dump(),
        )

    prediction_request = PredictionRequest(uuid, model_name, data)
    prediction_request.user_id = current_user.id
    captured_ctx = capture_request_context()
    background_tasks.add_task(_run_prediction_task, prediction_request, captured_ctx)

    return create_success_response(
        data={"uuid": prediction_request.uuid},
        message="Prediction task created successfully",
    )


@router.get("/getPredictionsList")
async def get_predictions_list(
    current_user: Annotated[User, Depends(get_current_active_user)],
    page: Annotated[int, Query(ge=1, description="Page number (1-based)")] = 1,
    page_size: Annotated[int, Query(ge=1, le=200, description="Items per page")] = 50,
) -> SuccessResponse[PaginatedResponse[dict[str, Any]]]:
    """Get a paginated list of all predictions.

    Returns:
        Success response with a paginated list of prediction tasks.

    """
    # Lightweight metadata-only query (no BLOB deserialization), scoped to the
    # rows the current user may access (own + legacy/unowned). Pagination is
    # pushed down to SQL (OFFSET/LIMIT) rather than slicing in memory.
    offset = (page - 1) * page_size
    page_predictions, total = await PredictionService.get_predictions_list(
        user_id=current_user.id,
        offset=offset,
        limit=page_size,
    )

    items: list[dict[str, Any]] = [
        {
            "task_name": prediction["task_name"],
            "model_name": prediction["model_name"],
            "function_count": prediction.get("function_count", 0),
            "avg_confidence": prediction.get("avg_confidence"),
        }
        for prediction in page_predictions
    ]

    return create_success_response(
        data=create_paginated_response(items, total, page, page_size),
        message="Predictions list retrieved successfully",
    )


@router.get(
    "/getPrediction",
    response_model=None,
    summary="Get prediction results",
    description="Get the results of a specific prediction task for a model.",
)
async def get_prediction(
    current_user: Annotated[User, Depends(get_current_active_user)],
    model_name: Annotated[ModelName, Query()],
    task_name: Annotated[TaskName, Query()],
) -> SuccessResponse[dict[str, Any]]:
    """Get the results of a specific prediction task for a model."""
    prediction = await PredictionService.get_prediction(task_name, model_name, current_user.id)

    if not prediction:
        raise HTTPException(
            status_code=404,
            detail=create_error_response(
                error_code="PREDICTION_NOT_FOUND",
                error_message="Prediction not found",
            ).model_dump(),
        )

    assert_owned(prediction, current_user, "prediction")

    return create_success_response(
        data={
            "prediction": {
                "task_name": prediction.task_name,
                "model_name": prediction.model_name,
                "predictions": prediction.predictions,
            },
        },
        message="Prediction retrieved successfully",
    )


@router.delete(
    "/deletePrediction",
    summary="Delete a prediction",
    description="Delete a single prediction task by task name.",
)
@catch_http_exception(status_code=500, error_code="DELETE_ERROR", message="Failed to delete prediction")
async def delete_prediction(
    current_user: Annotated[User, Depends(get_current_active_user)],
    task_name: Annotated[TaskName, Query()],
) -> SuccessResponse[dict[str, Any]]:
    """Delete a single prediction task by task name."""
    # Scoped to the caller: returns the caller's id only if they own a
    # prediction with this name, else None. A None owner means the caller has
    # no such task -> 404 (do not rely on assert_owned, which passes for a
    # None owner under the unowned-row rule).
    owner = await PredictionRepository.get_owner_by_task(task_name, current_user.id)
    if owner is None:
        raise HTTPException(
            status_code=404,
            detail=create_error_response(
                error_code="PREDICTION_NOT_FOUND",
                error_message="Prediction not found",
            ).model_dump(),
        )
    # The delete is additionally scoped to the caller so a same-named row
    # owned by another user can never be removed.
    await PredictionService.delete_prediction(task_name, user_id=current_user.id)

    return create_success_response(data={}, message="Prediction deleted successfully")


@router.delete(
    "/deletePredictions",
    summary="Delete multiple predictions",
    description="Delete multiple prediction tasks by comma-separated task names.",
)
@catch_http_exception(status_code=500, error_code="DELETE_PREDICTIONS_ERROR", message="Failed to delete predictions")
async def delete_predictions(
    current_user: Annotated[User, Depends(get_current_active_user)],
    task_names: Annotated[str, Query()],
) -> SuccessResponse[dict[str, Any]]:
    """Delete multiple prediction tasks by comma-separated task names."""
    names = [name.strip() for name in task_names.split(",") if name.strip()]
    if not names:
        raise HTTPException(
            status_code=400,
            detail=create_error_response(
                error_code="INVALID_TASK_NAMES",
                error_message="At least one task name must be provided",
            ).model_dump(),
        )

    deleted: list[str] = []
    failed: list[str] = []
    for name in names:
        try:
            owner = await PredictionRepository.get_owner_by_task(name, current_user.id)
            if owner is None:
                logger.warning("Prediction '{}' not found for user {}", name, current_user.id)
                failed.append(name)
                continue
            await PredictionService.delete_prediction(name, user_id=current_user.id)
            deleted.append(name)
        except Exception as exc:
            logger.warning("Failed to delete prediction '{}': {}", name, exc)
            failed.append(name)

    data = {"deleted": deleted, "failed": failed}
    message = f"Deleted {len(deleted)} prediction(s)"
    if failed:
        message += f"; failed to delete {len(failed)}: {', '.join(failed)}"

    return create_success_response(data=data, message=message)


@router.get(
    "/getPredictionDetails",
    response_model=None,
    summary="Get prediction details",
    description=(
        "Retrieve detailed prediction results for a specific function by comparing "
        "model tokens against prediction tokens."
    ),
)
async def get_prediction_details(
    current_user: Annotated[User, Depends(get_current_active_user)],
    model_name: Annotated[ModelName, Query()],
    function_name: Annotated[FunctionName, Query()],
    task_name: Annotated[TaskName, Query()],
) -> SuccessResponse[dict[str, Any]]:
    """Get detailed prediction results for a specific function."""
    try:
        # Ownership: the prediction must be accessible.
        owner = await PredictionRepository.get_owner_by_task(task_name, current_user.id)
        if owner is None:
            raise HTTPException(
                status_code=404,
                detail=create_error_response(
                    error_code="PREDICTION_NOT_FOUND",
                    error_message="Prediction not found",
                ).model_dump(),
            )

        prediction_data, prediction_tokens = await PredictionService.get_prediction_function_details(
            task_name,
            model_name,
            function_name,
            current_user.id,
        )

        if not prediction_data:
            raise HTTPException(
                status_code=404,
                detail=create_error_response(
                    error_code="PREDICTION_NOT_FOUND",
                    error_message="Prediction not found",
                ).model_dump(),
            )

        # The functions DB is keyed by the *training* binary's function names,
        # while the URL carries the *predicted* binary's function name. The
        # prediction row stores the model's predicted label (a training-binary
        # function name) under "prediction" — use it to locate the original
        # function so both binaries can be shown side by side. Fall back to
        # the URL name when the label is absent (e.g. legacy/seeded data).
        original_name = prediction_data.get("prediction") or function_name
        model_info = await FunctionRepository.get(model_name, original_name) if original_name else None

        if model_info is not None:
            assert_owned(model_info, current_user, "model")
            model_tokens = format_code(model_info.tokens)
        else:
            model_tokens = MODEL_FUNCTION_NOT_FOUND_PLACEHOLDER

    except (TypeError, IndexError, KeyError, AttributeError):
        logger.exception(
            "Failed to retrieve prediction details for task={}, model={}, function={}",
            task_name,
            model_name,
            function_name,
        )
        raise HTTPException(
            status_code=400,
            detail=create_error_response(
                error_code="RETRIEVAL_ERROR",
                error_message="Could not retrieve details",
            ).model_dump(),
        )

    return create_success_response(
        data={
            "task_name": escape(task_name),
            "model_name": escape(model_name),
            "function_name": escape(function_name),
            "model_tokens": model_tokens,
            "prediction_tokens": prediction_tokens,
        },
        message="Prediction details retrieved successfully",
    )
