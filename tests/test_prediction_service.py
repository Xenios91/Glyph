"""Unit tests for ``PredictionService.save_prediction_functions`` cutoff filtering.

The service is the single persistence choke point for both prediction-creation
paths. These tests verify that functions whose captured confidence falls below
the cutoff are excluded *before* ``PredictionRepository.save`` is called, that
``avg_confidence`` is computed from the kept functions only, and that functions
with a missing confidence (``None``) are always kept.
"""

from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from app.processing.steps import DEFAULT_CONFIDENCE_CUTOFF
from app.services.prediction_service import PredictionService
from app.services.request_handler import PredictionRequest

REPO_PATH = "app.services.prediction_service.PredictionRepository"


def _func(name: str) -> dict[str, Any]:
    """A minimal function dict (``tokenList`` is required by the request handler)."""
    return {"functionName": name, "tokenList": ["int", "main"]}


def _make_request(functions: list[dict[str, Any]]) -> PredictionRequest:
    """Build a real ``PredictionRequest`` wrapping the given function dicts."""
    return PredictionRequest(
        "req-uuid",
        "test_model",
        {
            "taskName": "test_task",
            "functionsMap": {
                "functions": functions,
                "erroredFunctions": [],
            },
        },
    )


def _saved(mock_repo: Any) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Return ``(functions, kwargs)`` captured from the single ``save()`` call."""
    mock_repo.save.assert_awaited_once()
    call = mock_repo.save.call_args
    # save(task_name, model_name, functions, user_id=..., avg_confidence=...)
    return call.args[2], call.kwargs


class TestSavePredictionFunctionsCutoff:
    """Confidence-cutoff filtering at the persistence choke point."""

    @pytest.mark.asyncio
    async def test_mixed_confidences_filters_below_cutoff(self) -> None:
        """Only functions at/above the cutoff are persisted; avg uses kept only."""
        request = _make_request([_func("f1"), _func("f2"), _func("f3")])
        with patch(REPO_PATH) as mock_repo:
            mock_repo.save = AsyncMock()
            await PredictionService.save_prediction_functions(
                request,
                ["a", "b", "c"],
                # Confidence is the max class probability per row: f1=90.0, f2=70.0,
                # f3=20.0 (five equal classes so the max is 20.0, below the cutoff).
                prediction_probabilities=[[90.0, 10.0], [70.0, 30.0], [20.0, 20.0, 20.0, 20.0, 20.0]],
                confidence_cutoff=50.0,
            )
            functions, kwargs = _saved(mock_repo)

        assert [f["functionName"] for f in functions] == ["f1", "f2"]  # f3 (20.0) dropped
        assert functions[0]["confidence"] == 90.0
        assert functions[1]["confidence"] == 70.0
        assert kwargs["avg_confidence"] == 80.0  # (90 + 70) / 2, kept only

    @pytest.mark.asyncio
    async def test_cutoff_zero_keeps_all_scored(self) -> None:
        """A cutoff of 0 is a valid value (handled via ``is None``) and keeps all scored."""
        request = _make_request([_func("f1"), _func("f2")])
        with patch(REPO_PATH) as mock_repo:
            mock_repo.save = AsyncMock()
            await PredictionService.save_prediction_functions(
                request,
                ["a", "b"],
                prediction_probabilities=[[50.0, 50.0], [10.0, 90.0]],
                confidence_cutoff=0.0,
            )
            functions, kwargs = _saved(mock_repo)

        assert [f["functionName"] for f in functions] == ["f1", "f2"]
        assert kwargs["avg_confidence"] == 70.0  # (50 + 90) / 2

    @pytest.mark.asyncio
    async def test_all_below_cutoff_saves_empty(self) -> None:
        """When every scored function is below the cutoff, an empty list is saved."""
        request = _make_request([_func("f1"), _func("f2")])
        with patch(REPO_PATH) as mock_repo:
            mock_repo.save = AsyncMock()
            await PredictionService.save_prediction_functions(
                request,
                ["a", "b"],
                # Both max class probabilities are below the cutoff (20.0 and 30.0).
                prediction_probabilities=[[20.0, 20.0, 20.0, 20.0, 20.0], [10.0, 30.0, 30.0, 30.0]],
                confidence_cutoff=50.0,
            )
            functions, kwargs = _saved(mock_repo)

        assert functions == []
        assert kwargs["avg_confidence"] is None

    @pytest.mark.asyncio
    async def test_missing_confidence_kept_despite_high_cutoff(self) -> None:
        """A function with no captured confidence is kept even above the cutoff."""
        request = _make_request([_func("f1"), _func("f2")])
        with patch(REPO_PATH) as mock_repo:
            mock_repo.save = AsyncMock()
            await PredictionService.save_prediction_functions(
                request,
                ["a", "b"],
                # f1 scored 95.0; f2 has no probability row -> confidence None.
                prediction_probabilities=[[95.0, 5.0], None],
                confidence_cutoff=99.0,
            )
            functions, kwargs = _saved(mock_repo)

        # f1 (95.0 < 99.0) is dropped; f2 (None) is kept.
        assert [f["functionName"] for f in functions] == ["f2"]
        assert "confidence" not in functions[0]
        assert kwargs["avg_confidence"] is None

    @pytest.mark.asyncio
    async def test_no_cutoff_applies_default_boundary(self) -> None:
        """Without a cutoff, DEFAULT_CONFIDENCE_CUTOFF is applied (50.0 kept, 49.99 dropped)."""
        request = _make_request([_func("f1"), _func("f2")])
        with patch(REPO_PATH) as mock_repo:
            mock_repo.save = AsyncMock()
            await PredictionService.save_prediction_functions(
                request,
                ["a", "b"],
                # 3-class rows so the max can sit just below 50.0 (2-class rows
                # summing to 100 always have a max of >= 50.0).
                prediction_probabilities=[[50.0, 25.0, 25.0], [49.99, 25.0, 25.01]],
            )
            functions, kwargs = _saved(mock_repo)

        assert DEFAULT_CONFIDENCE_CUTOFF == 50.0
        assert [f["functionName"] for f in functions] == ["f1"]  # f2 (49.99) dropped
        assert functions[0]["confidence"] == 50.0
        assert kwargs["avg_confidence"] == 50.0
