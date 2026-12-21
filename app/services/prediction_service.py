"""Prediction service for Glyph application.

Handles retrieval, listing, deletion, and persistence of prediction
results.
"""

from typing import Any

from loguru import logger

from app.database.prediction_repository import PredictionRepository
from app.exceptions import PredictionNotFoundError
from app.services.request_handler import PredictionRequest
from app.utils.common import format_code


class PredictionService:
    """Service for prediction workflow management.

    Encapsulates business logic for validating task names, retrieving
    results, and managing stored predictions.
    """

    # --- Task Creation ---

    @staticmethod
    async def check_task_name_unique(task_name: str, user_id: int) -> bool:
        """Check whether a task name already exists *for the given user*.

        Despite the method name, this reports *existence*: it returns True
        when the user already owns a prediction with this task name (i.e. the
        name is not unique for them). A name owned by another user does not
        count, so users may share a task name.

        Args:
            task_name: The task name to check.
            user_id: The caller's user id.

        Returns:
            True if the user already owns a prediction with this name,
            False otherwise.

        """
        return await PredictionRepository.task_name_exists(task_name, user_id)

    # --- Query Operations ---

    @staticmethod
    async def get_predictions_list(
        user_id: int,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[list[dict[str, Any]], int]:
        """Get a paginated list of prediction metadata for a user.

        Uses a lightweight metadata-only query that does not deserialize the
        ``functions_data`` BLOBs, and scopes the result deny-by-default to the
        user's own rows: unowned/legacy rows (``user_id`` IS NULL) are
        excluded, matching the ``can_access`` rule (the anonymous user, id 0,
        sees rows created with ``user_id`` 0).

        Args:
            user_id: The current user's id (0 for anonymous).
            offset: Number of records to skip.
            limit: Maximum number of records to return.

        Returns:
            Tuple of (metadata list, total count). Each metadata item is a
            dict with ``task_name``, ``model_name``, ``function_count`` and
            ``user_id``.

        """
        # Push pagination down to SQL (OFFSET/LIMIT) and get the true total from
        # a dedicated COUNT query instead of loading every row into memory.
        page_predictions = await PredictionRepository.get_predictions_metadata_for_user(
            user_id,
            offset=offset,
            limit=limit,
        )
        total = await PredictionRepository.count_for_user(user_id)
        return page_predictions, total

    @staticmethod
    async def get_prediction(
        task_name: str,
        model_name: str,
        user_id: int | None = None,
    ) -> Any:
        """Get a single prediction result.

        Scoped to the caller when ``user_id`` is provided so a same-named row
        owned by another user is never returned.

        Args:
            task_name: The prediction task name.
            model_name: The model name used for prediction.
            user_id: The caller's user id (0 for anonymous). When provided, only
                the caller's own row is considered (unowned/legacy rows are
                excluded, matching the deny-by-default ``can_access`` rule).

        Returns:
            PredictionResult object.

        Raises:
            PredictionNotFoundError: If prediction does not exist.

        """
        prediction = await PredictionRepository.get(task_name, model_name, user_id)
        if prediction is None:
            raise PredictionNotFoundError(task_name, model_name)
        return prediction

    @staticmethod
    async def get_prediction_function_details(
        task_name: str,
        model_name: str,
        function_name: str,
        user_id: int | None = None,
    ) -> tuple[dict[str, Any], str]:
        """Fetch a single function's prediction data and its formatted tokens.

        Shared core for the ``getPredictionDetails`` endpoints. The raw
        prediction data is returned alongside the formatted tokens so callers
        can apply their own presence checks (404 vs. placeholder) before
        rendering.

        Scoped to the caller when ``user_id`` is provided so a same-named row
        owned by another user is never returned.

        Args:
            task_name: The prediction task name.
            model_name: The model name used for prediction.
            function_name: The function to retrieve details for.
            user_id: The caller's user id (0 for anonymous). When provided, only
                the caller's own row is considered (unowned/legacy rows are
                excluded, matching the deny-by-default ``can_access`` rule).

        Returns:
            Tuple of (raw prediction data, formatted prediction tokens). The
            data value is None when no prediction exists for the function, and
            the tokens string is empty in that case as well.

        """
        prediction_data = await PredictionRepository.get_prediction_function(
            task_name,
            model_name,
            function_name,
            user_id,
        )
        prediction_tokens = format_code(prediction_data.get("tokens", "") if prediction_data else "")
        return prediction_data, prediction_tokens

    # --- Deletion ---

    @staticmethod
    async def delete_prediction(
        task_name: str,
        model_name: str | None = None,
        user_id: int | None = None,
    ) -> None:
        """Delete a prediction task.

        Args:
            task_name: The prediction task name to delete.
            model_name: Optional model name to scope the deletion.
            user_id: When provided, the delete is additionally scoped to rows
                owned by this user, so another user's same-named task is never
                touched.

        """
        await PredictionRepository.delete(task_name, model_name, user_id)
        logger.info("Prediction deleted: task_name={}, model_name={}", task_name, model_name)

    @staticmethod
    async def delete_predictions_for_model(model_name: str, user_id: int | None = None) -> None:
        """Delete predictions for a given model.

        Scoped to the caller when ``user_id`` is provided so another user's
        predictions for the same model are never touched. When ``user_id`` is
        None the delete is unscoped (legacy/admin cleanup behavior).

        Args:
            model_name: The model whose predictions should be deleted.
            user_id: The caller's user id (0 for anonymous). When provided, only
                the caller's own rows are deleted (unowned/legacy rows and rows
                owned by another user are left untouched).

        """
        await PredictionRepository.delete_model_predictions(model_name, user_id)
        logger.info("All predictions deleted for model: {}", model_name)

    # --- Prediction Persistence ---

    @staticmethod
    async def save_prediction_functions(
        prediction_request: "PredictionRequest",
        predictions: list[str],
        prediction_probabilities: list[Any] | None = None,
        confidence_cutoff: float | None = None,
    ) -> None:
        """Merge predictions with functions and persist to database.

        When per-class probabilities are provided, each function's model
        confidence (the maximum class probability, 0-100) is stored on the
        function dict, and the task's average confidence is denormalized onto
        the prediction row for lightweight list queries.

        Functions whose confidence falls below the cutoff are excluded before
        persistence, so sub-threshold predictions never reach the database, the
        API responses, or the UI. Functions with a missing confidence (None)
        are always kept: a missing score is not a below-threshold score, and
        dropping them would lose data if probability capture fails.

        Args:
            prediction_request: The prediction request containing functions.
            predictions: List of predicted labels.
            prediction_probabilities: Optional list of per-class probability
                rows (each row sums to 100), aligned with *predictions*.
            confidence_cutoff: Optional 0-100 confidence cutoff; functions with
                a captured confidence below it are excluded. When None, the
                default cutoff from the pipeline is applied.

        """
        # Imported lazily to avoid a module-level dependency on the processing
        # layer (PLC0415): app.processing.steps does not import this service.
        from app.processing.steps import DEFAULT_CONFIDENCE_CUTOFF

        functions: list[dict[str, Any]] = prediction_request.get_functions() or []
        task_name = prediction_request.task_name

        if functions and len(functions) == len(predictions):
            # ``is None`` (not ``or``) so an explicit cutoff of 0 is honored.
            threshold = confidence_cutoff if confidence_cutoff is not None else DEFAULT_CONFIDENCE_CUTOFF
            kept_functions: list[dict[str, Any]] = []
            confidences: list[float] = []
            for ctr, function in enumerate(functions):
                confidence = _function_confidence(prediction_probabilities, ctr)
                # Exclude only scored functions below the cutoff; missing
                # scores (None) are kept to preserve legacy behavior.
                if confidence is not None and confidence < threshold:
                    continue
                updated_function = function.copy()
                updated_function["prediction"] = predictions[ctr]
                if confidence is not None:
                    updated_function["confidence"] = confidence
                    confidences.append(confidence)
                kept_functions.append(updated_function)
            avg_confidence = round(sum(confidences) / len(confidences), 2) if confidences else None
            await PredictionRepository.save(
                task_name,
                prediction_request.model_name,
                kept_functions,
                user_id=prediction_request.user_id,
                avg_confidence=avg_confidence,
            )
        elif functions:
            logger.warning(
                "Mismatch between functions (%d) and predictions (%d) for task '%s'",
                len(functions),
                len(predictions),
                task_name,
            )


def _function_confidence(prediction_probabilities: list[Any] | None, index: int) -> float | None:
    """Return the model confidence for one prediction, or None if unavailable.

    Confidence is the maximum class probability for the row (already scaled to
    a 0-100 percentage by the pipeline). Returns None when probabilities were
    not captured or the row is missing/malformed, so the UI can fall back to
    "—".

    Args:
        prediction_probabilities: List of per-class probability rows, or None.
        index: Position of the function within the prediction list.

    """
    if not prediction_probabilities or index >= len(prediction_probabilities):
        return None
    row = prediction_probabilities[index]
    try:
        return float(max(row))
    except (TypeError, ValueError):
        return None
