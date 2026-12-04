"""Tests for dangerous functions API v1 endpoints."""

import json
from collections.abc import AsyncGenerator, AsyncIterator
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

import pytest_asyncio
from app.auth.dependencies import get_current_active_user
from app.config.settings import LLMConfig
from app.database.models import Base, LLMAnalysisResult
from app.database.session_handler import (
    DB_TABLE_MAP,
    async_engines,
    dispose_async_engines,
    init_async_databases,
)
from app.services.llm_analysis_service import FindingAnalysis
from sqlalchemy.exc import SQLAlchemyError

from tests.conftest import set_dependency_override
from tests.factories import (
    make_mock_binary,
    make_mock_binary_function,
    make_mock_function,
    make_mock_model,
    make_mock_user,
)

# ---------------------------------------------------------------------------
# GET /catalog tests
# ---------------------------------------------------------------------------


class TestGetCatalog:
    """Tests for GET /catalog endpoint."""

    def test_get_full_catalog(self, dangerous_functions_client: Any) -> None:
        """Test retrieving full catalog without category filter."""
        response = dangerous_functions_client.get("/dangerous-functions/catalog")
        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        assert "entries" in data["data"]
        assert "categories" in data["data"]
        assert len(data["data"]["entries"]) > 0
        assert len(data["data"]["categories"]) > 0

    def test_catalog_entry_structure(self, dangerous_functions_client: Any) -> None:
        """Test that catalog entries have correct structure."""
        response = dangerous_functions_client.get("/dangerous-functions/catalog")
        data = response.json()
        entries = data["data"]["entries"]
        assert len(entries) > 0
        entry = entries[0]
        assert "name" in entry
        assert "category" in entry
        assert "severity" in entry
        assert "cwe" in entry
        assert "description" in entry
        assert "safe_alternative" in entry

    def test_catalog_categories(self, dangerous_functions_client: Any) -> None:
        """Test that categories list includes expected values."""
        response = dangerous_functions_client.get("/dangerous-functions/catalog")
        data = response.json()
        categories = data["data"]["categories"]
        assert "Buffer Overflow" in categories
        assert "Format String" in categories

    def test_get_catalog_by_category(self, dangerous_functions_client: Any) -> None:
        """Test filtering catalog by category."""
        response = dangerous_functions_client.get("/dangerous-functions/catalog?category=Buffer Overflow")
        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        entries = data["data"]["entries"]
        assert len(entries) > 0
        for entry in entries:
            assert entry["category"] == "Buffer Overflow"

    def test_get_catalog_by_unknown_category(self, dangerous_functions_client: Any) -> None:
        """Test filtering by unknown category returns empty list."""
        response = dangerous_functions_client.get("/dangerous-functions/catalog?category=Nonexistent")
        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        assert data["data"]["entries"] == []


# ---------------------------------------------------------------------------
# GET /catalog/{function_name} tests
# ---------------------------------------------------------------------------


class TestGetCatalogEntry:
    """Tests for GET /catalog/{function_name} endpoint."""

    def test_get_existing_entry(self, dangerous_functions_client: Any) -> None:
        """Test retrieving existing catalog entry."""
        response = dangerous_functions_client.get("/dangerous-functions/catalog/strcpy")
        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        assert data["data"]["name"] == "strcpy"
        assert data["data"]["category"] == "Buffer Overflow"

    def test_get_nonexistent_entry(self, dangerous_functions_client: Any) -> None:
        """Test retrieving nonexistent entry returns error response."""
        response = dangerous_functions_client.get("/dangerous-functions/catalog/safe_function_xyz")
        assert response.status_code == 200
        data = response.json()
        assert data["success"] is False
        assert "not found" in data["error"]["message"].lower()

    def test_get_entry_case_insensitive(self, dangerous_functions_client: Any) -> None:
        """Test catalog lookup is case-insensitive."""
        response = dangerous_functions_client.get("/dangerous-functions/catalog/STRCPY")
        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        assert data["data"]["name"] == "strcpy"

    def test_entry_response_structure(self, dangerous_functions_client: Any) -> None:
        """Test entry response has all required fields."""
        response = dangerous_functions_client.get("/dangerous-functions/catalog/gets")
        data = response.json()
        entry = data["data"]
        assert entry["name"] == "gets"
        assert entry["severity"] == "Critical"
        assert "CWE" in entry["cwe"]
        assert len(entry["description"]) > 0
        assert len(entry["safe_alternative"]) > 0


# ---------------------------------------------------------------------------
# GET /available-models tests
# ---------------------------------------------------------------------------


class TestGetAvailableModels:
    """Tests for GET /available-models endpoint."""

    def test_get_available_models(self, dangerous_functions_client: Any) -> None:
        """Test retrieving available models and prediction tasks."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        with (
            patch("app.api.v1.endpoints.dangerous_functions.ModelRepository") as mock_ml,
            patch("app.api.v1.endpoints.dangerous_functions.PredictionRepository") as mock_pred,
        ):
            mock_ml.get_models_list_for_user = AsyncMock(return_value=["model_a", "model_b"])
            mock_pred.get_task_names_for_user = AsyncMock(return_value=["task_1"])

            response = dangerous_functions_client.get("/dangerous-functions/available-models")
            assert response.status_code == 200
            data = response.json()
            assert data["success"] is True
            assert "model_a" in data["data"]["models"]
            assert "model_b" in data["data"]["models"]
            assert "task_1" in data["data"]["prediction_tasks"]

    def test_get_available_models_empty(self, dangerous_functions_client: Any) -> None:
        """Test empty models and predictions list."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        with (
            patch("app.api.v1.endpoints.dangerous_functions.ModelRepository") as mock_ml,
            patch("app.api.v1.endpoints.dangerous_functions.PredictionRepository") as mock_pred,
        ):
            mock_ml.get_models_list_for_user = AsyncMock(return_value=[])
            mock_pred.get_task_names_for_user = AsyncMock(return_value=[])

            response = dangerous_functions_client.get("/dangerous-functions/available-models")
            assert response.status_code == 200
            data = response.json()
            assert data["data"]["models"] == []
            assert data["data"]["prediction_tasks"] == []

    def test_get_available_models_no_auth(self, dangerous_functions_client: Any) -> None:
        """Test that endpoint requires authentication (mocked dependency raises)."""
        from fastapi import HTTPException

        def raise_unauthenticated() -> None:
            raise HTTPException(status_code=401, detail="Not authenticated")

        set_dependency_override(dangerous_functions_client, get_current_active_user, raise_unauthenticated)
        response = dangerous_functions_client.get("/dangerous-functions/available-models")
        assert response.status_code == 401


# ---------------------------------------------------------------------------
# POST /scan tests
# ---------------------------------------------------------------------------


class TestScanEndpoint:
    """Tests for POST /scan endpoint."""

    def test_scan_missing_target(self, dangerous_functions_client: Any) -> None:
        """Test scan with neither modelName nor taskName returns 400."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        response = dangerous_functions_client.post(
            "/dangerous-functions/scan",
            json={},
        )
        assert response.status_code == 400
        assert "modelName" in response.json()["detail"] or "taskName" in response.json()["detail"]

    def test_scan_model_not_found(self, dangerous_functions_client: Any) -> None:
        """Test scan with nonexistent model returns 404."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        with patch("app.api.v1.endpoints.dangerous_functions.ModelRepository") as mock_ml:
            mock_ml.get = AsyncMock(return_value=None)

            response = dangerous_functions_client.post(
                "/dangerous-functions/scan",
                json={"modelName": "nonexistent_model"},
            )
            assert response.status_code == 404
            assert "not found" in response.json()["detail"].lower()

    def test_scan_task_not_found(self, dangerous_functions_client: Any) -> None:
        """Test scan with nonexistent task returns 404."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        with patch("app.api.v1.endpoints.dangerous_functions.PredictionRepository") as mock_pred:
            mock_pred.get_for_user = AsyncMock(return_value=None)

            response = dangerous_functions_client.post(
                "/dangerous-functions/scan",
                json={"taskName": "nonexistent_task"},
            )
            assert response.status_code == 404
            assert "not found" in response.json()["detail"].lower()

    def test_scan_model_no_functions(self, dangerous_functions_client: Any) -> None:
        """Test scan of model with no functions returns empty report."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        with (
            patch("app.api.v1.endpoints.dangerous_functions.ModelRepository") as mock_ml,
            patch("app.api.v1.endpoints.dangerous_functions.FunctionRepository") as mock_func,
        ):
            mock_ml.get = AsyncMock(return_value=make_mock_model("empty_model"))
            mock_func.get_functions = AsyncMock(return_value=[])

            response = dangerous_functions_client.post(
                "/dangerous-functions/scan",
                json={"modelName": "empty_model"},
            )
            assert response.status_code == 200
            data = response.json()
            assert data["success"] is True
            assert data["data"]["total_functions_scanned"] == 0
            assert data["data"]["total_found"] == 0

    def test_scan_model_with_dangerous_functions(self, dangerous_functions_client: Any) -> None:
        """Test scan detects dangerous functions in model."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        mock_funcs = [
            make_mock_function("vuln_func1", "0x401000", "char buf[100]; strcpy(buf, src);"),
            make_mock_function("vuln_func2", "0x402000", "char buf[64]; gets(buf);"),
            make_mock_function("safe_func", "0x403000", "int x = 5; return x;"),
        ]

        with (
            patch("app.api.v1.endpoints.dangerous_functions.ModelRepository") as mock_ml,
            patch("app.api.v1.endpoints.dangerous_functions.FunctionRepository") as mock_func,
        ):
            mock_ml.get = AsyncMock(return_value=make_mock_model("test_model"))
            mock_func.get_functions = AsyncMock(return_value=mock_funcs)

            response = dangerous_functions_client.post(
                "/dangerous-functions/scan",
                json={"modelName": "test_model"},
            )
            assert response.status_code == 200
            data = response.json()
            assert data["success"] is True
            report = data["data"]
            assert report["model_name"] == "test_model"
            assert report["total_functions_scanned"] == 3
            assert report["total_found"] >= 2  # strcpy and gets
            assert report["critical_count"] >= 1  # gets is Critical
            assert report["high_count"] >= 1  # strcpy is High

    def test_scan_report_structure(self, dangerous_functions_client: Any) -> None:
        """Test scan report has correct structure."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        mock_funcs = [
            make_mock_function("sprintf", "0x401000", "sprintf(buf, fmt, arg);"),
        ]

        with (
            patch("app.api.v1.endpoints.dangerous_functions.ModelRepository") as mock_ml,
            patch("app.api.v1.endpoints.dangerous_functions.FunctionRepository") as mock_func,
        ):
            mock_ml.get = AsyncMock(return_value=make_mock_model("test_model"))
            mock_func.get_functions = AsyncMock(return_value=mock_funcs)

            response = dangerous_functions_client.post(
                "/dangerous-functions/scan",
                json={"modelName": "test_model"},
            )
            data = response.json()
            report = data["data"]
            # Check report fields
            assert "model_name" in report
            assert "total_functions_scanned" in report
            assert "total_found" in report
            assert "critical_count" in report
            assert "high_count" in report
            assert "medium_count" in report
            assert "low_count" in report
            assert "results" in report

    def test_scan_result_structure(self, dangerous_functions_client: Any) -> None:
        """Test individual scan results have correct structure."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        mock_funcs = [
            make_mock_function("my_func", "0xDEADBEEF", "strcpy(dst, src); return 0;"),
        ]

        with (
            patch("app.api.v1.endpoints.dangerous_functions.ModelRepository") as mock_ml,
            patch("app.api.v1.endpoints.dangerous_functions.FunctionRepository") as mock_func,
        ):
            mock_ml.get = AsyncMock(return_value=make_mock_model("test_model"))
            mock_func.get_functions = AsyncMock(return_value=mock_funcs)

            response = dangerous_functions_client.post(
                "/dangerous-functions/scan",
                json={"modelName": "test_model"},
            )
            data = response.json()
            results = data["data"]["results"]
            assert len(results) >= 1
            result = results[0]
            assert "function_name" in result
            assert "containing_function" in result
            assert "entrypoint" in result
            assert "category" in result
            assert "severity" in result
            assert "cwe" in result
            assert "description" in result
            assert "safe_alternative" in result
            assert "usage_context" in result

    def test_scan_preserves_entrypoint(self, dangerous_functions_client: Any) -> None:
        """Test that memory address is preserved in results."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        mock_funcs = [
            make_mock_function("my_wrapper", "0xCAFE0000", "gets(buf);"),
        ]

        with (
            patch("app.api.v1.endpoints.dangerous_functions.ModelRepository") as mock_ml,
            patch("app.api.v1.endpoints.dangerous_functions.FunctionRepository") as mock_func,
        ):
            mock_ml.get = AsyncMock(return_value=make_mock_model("test_model"))
            mock_func.get_functions = AsyncMock(return_value=mock_funcs)

            response = dangerous_functions_client.post(
                "/dangerous-functions/scan",
                json={"modelName": "test_model"},
            )
            data = response.json()
            results = data["data"]["results"]
            assert len(results) >= 1
            assert results[0]["entrypoint"] == "0xCAFE0000"

    def test_scan_results_sorted_by_severity(self, dangerous_functions_client: Any) -> None:
        """Test that results are sorted by severity (Critical first)."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        mock_funcs = [
            make_mock_function("f1", "0x401000", "sprintf(buf, fmt);"),  # High
            make_mock_function("f2", "0x402000", "gets(buf);"),  # Critical
        ]

        with (
            patch("app.api.v1.endpoints.dangerous_functions.ModelRepository") as mock_ml,
            patch("app.api.v1.endpoints.dangerous_functions.FunctionRepository") as mock_func,
        ):
            mock_ml.get = AsyncMock(return_value=make_mock_model("test_model"))
            mock_func.get_functions = AsyncMock(return_value=mock_funcs)

            response = dangerous_functions_client.post(
                "/dangerous-functions/scan",
                json={"modelName": "test_model"},
            )
            data = response.json()
            results = data["data"]["results"]
            severities = [r["severity"] for r in results]
            if "Critical" in severities and "High" in severities:
                assert severities.index("Critical") < severities.index("High")

    def test_scan_requires_auth(self, dangerous_functions_client: Any) -> None:
        """Test that scan endpoint requires authentication (mocked dependency raises)."""
        from fastapi import HTTPException

        def raise_unauthenticated() -> None:
            raise HTTPException(status_code=401, detail="Not authenticated")

        set_dependency_override(dangerous_functions_client, get_current_active_user, raise_unauthenticated)
        response = dangerous_functions_client.post(
            "/dangerous-functions/scan",
            json={"modelName": "test_model"},
        )
        assert response.status_code == 401

    def test_scan_by_task_name(self, dangerous_functions_client: Any) -> None:
        """Test scanning by prediction task name."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        # Create mock prediction with pickled function data
        mock_prediction = Mock()
        mock_prediction.task_name = "test_task"
        mock_prediction.user_id = 1

        # Create pickled function data
        import pickle

        func_data: list[dict[str, str | list[str]]] = [
            {"functionName": "my_func", "lowAddress": "0x401000", "tokenList": ["strcpy(buf, src);"]},
        ]
        mock_prediction.functions_data = pickle.dumps(func_data)

        with patch("app.api.v1.endpoints.dangerous_functions.PredictionRepository") as mock_pred:
            mock_pred.get_for_user = AsyncMock(return_value=mock_prediction)

            response = dangerous_functions_client.post(
                "/dangerous-functions/scan",
                json={"taskName": "test_task"},
            )
            assert response.status_code == 200
            data = response.json()
            assert data["success"] is True
            assert data["data"]["total_found"] >= 1

    def test_scan_model_and_task_preference(self, dangerous_functions_client: Any) -> None:
        """Test that modelName takes precedence when both provided."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        mock_funcs = [
            make_mock_function("strcpy", "0x401000", "strcpy(buf, src);"),
        ]

        with (
            patch("app.api.v1.endpoints.dangerous_functions.ModelRepository") as mock_ml,
            patch("app.api.v1.endpoints.dangerous_functions.FunctionRepository") as mock_func,
        ):
            mock_ml.get = AsyncMock(return_value=make_mock_model("test_model"))
            mock_func.get_functions = AsyncMock(return_value=mock_funcs)

            response = dangerous_functions_client.post(
                "/dangerous-functions/scan",
                json={"modelName": "test_model", "taskName": "test_task"},
            )
            assert response.status_code == 200
            data = response.json()
            assert data["data"]["model_name"] == "test_model"

    def test_scan_by_binary_id(self, dangerous_functions_client: Any) -> None:
        """Test scanning by binary id."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        mock_binary = make_mock_binary(binary_id=1, name="test.elf", uploaded_by=1)
        mock_bin_funcs = [
            make_mock_binary_function("vuln_func", "0x401000", "char buf[100]; strcpy(buf, src);"),
        ]

        with patch("app.api.v1.endpoints.dangerous_functions.BinaryRepository") as mock_bin:
            mock_bin.get = AsyncMock(return_value=mock_binary)
            mock_bin.get_functions = AsyncMock(return_value=mock_bin_funcs)

            response = dangerous_functions_client.post(
                "/dangerous-functions/scan",
                json={"binaryId": 1},
            )
        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        assert data["data"]["model_name"] == "test.elf"
        assert data["data"]["total_found"] >= 1

    def test_scan_binary_not_found(self, dangerous_functions_client: Any) -> None:
        """Test scan with a nonexistent binary returns 404."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        with patch("app.api.v1.endpoints.dangerous_functions.BinaryRepository") as mock_bin:
            mock_bin.get = AsyncMock(return_value=None)

            response = dangerous_functions_client.post(
                "/dangerous-functions/scan",
                json={"binaryId": 999},
            )
        assert response.status_code == 404
        assert "not found" in response.json()["detail"].lower()

    def test_scan_binary_not_owner(self, dangerous_functions_client: Any) -> None:
        """Test scan on a binary owned by another user returns 403."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        mock_binary = make_mock_binary(binary_id=1, name="other.elf", uploaded_by=2)

        with patch("app.api.v1.endpoints.dangerous_functions.BinaryRepository") as mock_bin:
            mock_bin.get = AsyncMock(return_value=mock_binary)

            response = dangerous_functions_client.post(
                "/dangerous-functions/scan",
                json={"binaryId": 1},
            )
        assert response.status_code == 403

    def test_scan_rejects_extra_fields(self, dangerous_functions_client: Any) -> None:
        """Test that an unexpected field returns 422 (extra=forbid)."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        response = dangerous_functions_client.post(
            "/dangerous-functions/scan",
            json={"modelName": "test_model", "unexpected": "x"},
        )
        assert response.status_code == 422


# ---------------------------------------------------------------------------
# POST /llm-analysis tests
# ---------------------------------------------------------------------------


class TestLLMAnalysisEndpoint:
    """Tests for POST /llm-analysis endpoint."""

    @staticmethod
    def _make_finding(function_name: str, entrypoint: str = "0x401000") -> dict[str, Any]:
        return {
            "function_name": function_name,
            "containing_function": "main",
            "entrypoint": entrypoint,
            "category": "Buffer Overflow",
            "severity": "High",
            "cwe": "CWE-120",
            "description": "Unbounded copy",
            "safe_alternative": "strlcpy",
            "usage_context": ["strcpy(buf, src);"],
            "containing_function_code": "void main() { strcpy(buf, src); }",
        }

    @staticmethod
    def _make_llm(enabled: bool = True, base_url: str = "https://1.2.3.4") -> Any:
        # A public IP literal: the real SSRF guard resolves it deterministically
        # (no network lookup) and accepts it, so the success-path tests exercise
        # the genuine fail-fast endpoint validation rather than a stub.
        return LLMConfig(
            enabled=enabled,
            base_url=base_url,
            model="test-model",
            api_key="test-key",
        )

    @staticmethod
    def _make_report() -> Mock:
        report = Mock()
        report.user_id = None
        return report

    @staticmethod
    def _stream_items(analyses: list[FindingAnalysis]) -> Any:
        """Build an async iterator of (index, analysis) pairs, as stream_findings yields."""

        async def _gen() -> AsyncIterator[tuple[int, FindingAnalysis]]:
            for index, analysis in enumerate(analyses):
                yield index, analysis

        return _gen()

    @staticmethod
    def _parse_sse_events(body: str) -> list[tuple[str, dict[str, Any]]]:
        """Parse an SSE body into (event_type, data) tuples."""
        events: list[tuple[str, dict[str, Any]]] = []
        for raw_event in body.split("\n\n"):
            raw_event = raw_event.strip()
            if not raw_event:
                continue
            event_type = "message"
            data_lines: list[str] = []
            for line in raw_event.split("\n"):
                if line.startswith("event:"):
                    event_type = line[len("event:") :].strip()
                elif line.startswith("data:"):
                    data_lines.append(line[len("data:") :].strip())
            if data_lines:
                events.append((event_type, json.loads("\n".join(data_lines))))
        return events

    def test_llm_analysis_success(self, dangerous_functions_client: Any) -> None:
        """Test successful analysis streamed back as SSE events and persisted by default."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        analyses = [
            FindingAnalysis(status="success", analysis="Low risk.", model="test-model", elapsed_ms=12),
            FindingAnalysis(status="error", error="Request timed out", model="", elapsed_ms=1200),
        ]
        findings = [self._make_finding("strcpy"), self._make_finding("system", "0x402000")]

        with (
            patch(
                "app.api.v1.endpoints.dangerous_functions.resolve_user_llm_config",
                new=AsyncMock(return_value=self._make_llm()),
            ),
            patch(
                "app.api.v1.endpoints.dangerous_functions.stream_findings",
                new=Mock(return_value=self._stream_items(analyses)),
            ) as mock_analyze,
            patch("app.api.v1.endpoints.dangerous_functions.LLMResultRepository") as mock_repo,
            patch("app.api.v1.endpoints.dangerous_functions.ScanReportRepository") as mock_scan_repo,
        ):
            mock_scan_repo.get_report = AsyncMock(return_value=self._make_report())
            mock_repo.upsert_one = AsyncMock()

            response = dangerous_functions_client.post(
                "/dangerous-functions/llm-analysis",
                json={"target_name": "test_model", "findings": findings},
            )

        assert response.status_code == 200
        assert "text/event-stream" in response.headers["content-type"]

        events = self._parse_sse_events(response.text)
        result_events = [data for event_type, data in events if event_type == "result"]
        done_events = [data for event_type, data in events if event_type == "done"]
        assert len(result_events) == 2
        assert len(done_events) == 1

        # Each result event carries the finding's zero-based index and payload.
        by_index = {data["index"]: data for data in result_events}
        assert set(by_index.keys()) == {0, 1}
        assert by_index[0] == {
            "index": 0,
            "status": "success",
            "analysis": "Low risk.",
            "error": "",
            "model": "test-model",
            "elapsed_ms": 12,
            "is_vulnerability": None,
            "confidence": "",
            "verdict": "",
        }
        assert by_index[1]["status"] == "error"
        assert by_index[1]["error"] == "Request timed out"

        # The done event carries the summary counts.
        assert done_events[0] == {
            "target_name": "test_model",
            "total": 2,
            "succeeded": 1,
            "failed": 1,
            "saved": True,
        }

        # The service received the findings as dumped dicts, in order.
        passed_findings = mock_analyze.call_args_list[0].args[1]
        assert passed_findings[0]["function_name"] == "strcpy"
        assert passed_findings[1]["entrypoint"] == "0x402000"

        # One upserted row per finding (persisted as each result completes),
        # error row included.
        assert mock_repo.upsert_one.await_count == 2
        first_target, first_row = mock_repo.upsert_one.await_args_list[0].args
        assert first_target == "test_model"
        assert isinstance(first_row, LLMAnalysisResult)
        assert first_row.function_name == "strcpy"
        assert first_row.containing_function == "main"
        assert first_row.entrypoint == "0x401000"
        assert first_row.status == "success"
        assert first_row.analysis == "Low risk."
        assert first_row.model_name == "test-model"
        second_target, second_row = mock_repo.upsert_one.await_args_list[1].args
        assert second_target == "test_model"
        assert second_row.function_name == "system"
        assert second_row.status == "error"
        assert second_row.analysis == ""
        assert second_row.error == "Request timed out"

    def test_llm_analysis_save_false(self, dangerous_functions_client: Any) -> None:
        """Test that save=false skips persistence."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        analyses = [FindingAnalysis(status="success", analysis="ok", model="test-model", elapsed_ms=5)]

        with (
            patch(
                "app.api.v1.endpoints.dangerous_functions.resolve_user_llm_config",
                new=AsyncMock(return_value=self._make_llm()),
            ),
            patch(
                "app.api.v1.endpoints.dangerous_functions.stream_findings",
                new=Mock(return_value=self._stream_items(analyses)),
            ),
            patch("app.api.v1.endpoints.dangerous_functions.LLMResultRepository") as mock_repo,
            patch("app.api.v1.endpoints.dangerous_functions.ScanReportRepository") as mock_scan_repo,
        ):
            mock_repo.upsert_one = AsyncMock()
            mock_scan_repo.get_report = AsyncMock(return_value=self._make_report())

            response = dangerous_functions_client.post(
                "/dangerous-functions/llm-analysis",
                json={"target_name": "test_model", "save": False, "findings": [self._make_finding("strcpy")]},
            )

        assert response.status_code == 200
        done_events = [data for event_type, data in self._parse_sse_events(response.text) if event_type == "done"]
        assert len(done_events) == 1
        assert done_events[0]["saved"] is False
        mock_repo.upsert_one.assert_not_awaited()

    def test_llm_analysis_upsert_failure(self, dangerous_functions_client: Any) -> None:
        """Test that a persistence failure reports saved=false but the request still succeeds."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        analyses = [FindingAnalysis(status="success", analysis="ok", model="test-model", elapsed_ms=5)]

        with (
            patch(
                "app.api.v1.endpoints.dangerous_functions.resolve_user_llm_config",
                new=AsyncMock(return_value=self._make_llm()),
            ),
            patch(
                "app.api.v1.endpoints.dangerous_functions.stream_findings",
                new=Mock(return_value=self._stream_items(analyses)),
            ),
            patch("app.api.v1.endpoints.dangerous_functions.LLMResultRepository") as mock_repo,
            patch("app.api.v1.endpoints.dangerous_functions.ScanReportRepository") as mock_scan_repo,
        ):
            mock_repo.upsert_one = AsyncMock(side_effect=SQLAlchemyError("boom"))
            mock_scan_repo.get_report = AsyncMock(return_value=self._make_report())

            response = dangerous_functions_client.post(
                "/dangerous-functions/llm-analysis",
                json={"target_name": "test_model", "findings": [self._make_finding("strcpy")]},
            )

        assert response.status_code == 200
        done_events = [data for event_type, data in self._parse_sse_events(response.text) if event_type == "done"]
        assert len(done_events) == 1
        assert done_events[0]["saved"] is False
        assert done_events[0]["succeeded"] == 1

    def test_llm_analysis_not_configured(self, dangerous_functions_client: Any) -> None:
        """Test 503 when the LLM endpoint is disabled (real service fail-fast path)."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        with (
            patch(
                "app.api.v1.endpoints.dangerous_functions.resolve_user_llm_config",
                new=AsyncMock(return_value=self._make_llm(enabled=False)),
            ),
            patch("app.api.v1.endpoints.dangerous_functions.ScanReportRepository") as mock_scan_repo,
        ):
            mock_scan_repo.get_report = AsyncMock(return_value=self._make_report())
            response = dangerous_functions_client.post(
                "/dangerous-functions/llm-analysis",
                json={"target_name": "test_model", "findings": [self._make_finding("strcpy")]},
            )

        assert response.status_code == 503
        data = response.json()
        detail = data.get("detail", data)
        assert detail.get("error", {}).get("code", "") == "LLM_NOT_CONFIGURED"

    def test_llm_analysis_endpoint_blocked(self, dangerous_functions_client: Any) -> None:
        """Test 503 LLM_ENDPOINT_BLOCKED when the endpoint host is non-local.

        Uses the cloud-metadata link-local IP literal (169.254.169.254) so the
        real SSRF guard runs deterministically without any network access.
        Link-local is still blocked even for the LLM path (the "local" carve-out
        covers only loopback and RFC1918), so the rejection is reported as a
        proper pre-response HTTP error (not a broken stream).
        """
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        with (
            patch(
                "app.api.v1.endpoints.dangerous_functions.resolve_user_llm_config",
                new=AsyncMock(return_value=self._make_llm(base_url="http://169.254.169.254:11434")),
            ),
            patch("app.api.v1.endpoints.dangerous_functions.ScanReportRepository") as mock_scan_repo,
        ):
            mock_scan_repo.get_report = AsyncMock(return_value=self._make_report())
            response = dangerous_functions_client.post(
                "/dangerous-functions/llm-analysis",
                json={"target_name": "test_model", "findings": [self._make_finding("strcpy")]},
            )

        assert response.status_code == 503
        data = response.json()
        detail = data.get("detail", data)
        assert detail.get("error", {}).get("code", "") == "LLM_ENDPOINT_BLOCKED"

    def test_llm_analysis_endpoint_local_allowed(self, dangerous_functions_client: Any) -> None:
        """A local endpoint (loopback) passes the fail-fast validation.

        The LLM path permits local endpoints (loopback, ``localhost``, RFC1918)
        via the guard's ``allow_local`` carve-out, so a local LLM such as Ollama
        on ``http://127.0.0.1:11434`` is not rejected with 503. The real SSRF
        guard runs (loopback is an IP literal, so no network access is needed)
        and must accept the host; the request then proceeds to the (mocked)
        analysis stream.
        """
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        analyses = [FindingAnalysis(status="success", analysis="ok", model="test-model", elapsed_ms=5)]

        with (
            patch(
                "app.api.v1.endpoints.dangerous_functions.resolve_user_llm_config",
                new=AsyncMock(return_value=self._make_llm(base_url="http://127.0.0.1:11434")),
            ),
            patch(
                "app.api.v1.endpoints.dangerous_functions.stream_findings",
                new=Mock(return_value=self._stream_items(analyses)),
            ),
            patch("app.api.v1.endpoints.dangerous_functions.LLMResultRepository") as mock_repo,
            patch("app.api.v1.endpoints.dangerous_functions.ScanReportRepository") as mock_scan_repo,
        ):
            mock_repo.upsert_one = AsyncMock()
            mock_scan_repo.get_report = AsyncMock(return_value=self._make_report())
            response = dangerous_functions_client.post(
                "/dangerous-functions/llm-analysis",
                json={"target_name": "test_model", "findings": [self._make_finding("strcpy")]},
            )

        # The endpoint is NOT blocked: the request reaches the analysis stream
        # and streams a 200 response (no 503 LLM_ENDPOINT_BLOCKED).
        assert response.status_code == 200
        assert "text/event-stream" in response.headers["content-type"]
        done_events = [data for event_type, data in self._parse_sse_events(response.text) if event_type == "done"]
        assert len(done_events) == 1
        assert done_events[0]["succeeded"] == 1

    def test_llm_analysis_requires_auth(self, dangerous_functions_client: Any) -> None:
        """Test that the endpoint requires authentication (mocked dependency raises)."""
        from fastapi import HTTPException

        def raise_unauthenticated() -> None:
            raise HTTPException(status_code=401, detail="Not authenticated")

        set_dependency_override(dangerous_functions_client, get_current_active_user, raise_unauthenticated)
        response = dangerous_functions_client.post(
            "/dangerous-functions/llm-analysis",
            json={"target_name": "test_model", "findings": [self._make_finding("strcpy")]},
        )
        assert response.status_code == 401

    def test_llm_analysis_empty_findings(self, dangerous_functions_client: Any) -> None:
        """Test 422 when no findings are supplied."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)
        response = dangerous_functions_client.post(
            "/dangerous-functions/llm-analysis",
            json={"target_name": "test_model", "findings": []},
        )
        assert response.status_code == 422

    def test_llm_analysis_missing_target_name(self, dangerous_functions_client: Any) -> None:
        """Test 422 when target_name is missing."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)
        response = dangerous_functions_client.post(
            "/dangerous-functions/llm-analysis",
            json={"findings": [self._make_finding("strcpy")]},
        )
        assert response.status_code == 422

    def test_llm_analysis_too_many_findings(self, dangerous_functions_client: Any) -> None:
        """Test 422 when more than 1000 findings are supplied."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)
        findings = [self._make_finding(f"fn{i}", entrypoint=f"0x{i:06x}") for i in range(1001)]
        response = dangerous_functions_client.post(
            "/dangerous-functions/llm-analysis",
            json={"target_name": "test_model", "findings": findings},
        )
        assert response.status_code == 422

    def test_llm_analysis_accepts_more_than_100_findings(self, dangerous_functions_client: Any) -> None:
        """Regression: a real scan can produce more than 100 findings.

        The frontend sends every finding from the scan report, so a target with
        >100 dangerous-function matches must not be rejected with a 422.
        """
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        analyses = [
            FindingAnalysis(status="success", analysis="ok", model="test-model", elapsed_ms=1) for _ in range(150)
        ]

        with (
            patch(
                "app.api.v1.endpoints.dangerous_functions.resolve_user_llm_config",
                new=AsyncMock(return_value=self._make_llm()),
            ),
            patch(
                "app.api.v1.endpoints.dangerous_functions.stream_findings",
                new=Mock(return_value=self._stream_items(analyses)),
            ),
            patch("app.api.v1.endpoints.dangerous_functions.LLMResultRepository") as mock_repo,
            patch("app.api.v1.endpoints.dangerous_functions.ScanReportRepository") as mock_scan_repo,
        ):
            mock_repo.upsert_one = AsyncMock()
            mock_scan_repo.get_report = AsyncMock(return_value=self._make_report())

            findings = [self._make_finding(f"fn{i}", entrypoint=f"0x{i:06x}") for i in range(150)]
            response = dangerous_functions_client.post(
                "/dangerous-functions/llm-analysis",
                json={"target_name": "test_model", "findings": findings},
            )

        assert response.status_code == 200
        done_events = [data for event_type, data in self._parse_sse_events(response.text) if event_type == "done"]
        assert len(done_events) == 1
        assert done_events[0]["total"] == 150
        assert done_events[0]["succeeded"] == 150
        assert done_events[0]["saved"] is True

    def test_llm_analysis_accepts_long_target_name(self, dangerous_functions_client: Any) -> None:
        """Regression: binary names up to 256 chars must be accepted as target_name.

        The scan report stores the target name verbatim (up to 256 chars for
        binaries), and the frontend sends it back unchanged.
        """
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        analyses = [FindingAnalysis(status="success", analysis="ok", model="test-model", elapsed_ms=1)]
        long_name = "b" * 200

        with (
            patch(
                "app.api.v1.endpoints.dangerous_functions.resolve_user_llm_config",
                new=AsyncMock(return_value=self._make_llm()),
            ),
            patch(
                "app.api.v1.endpoints.dangerous_functions.stream_findings",
                new=Mock(return_value=self._stream_items(analyses)),
            ),
            patch("app.api.v1.endpoints.dangerous_functions.LLMResultRepository") as mock_repo,
            patch("app.api.v1.endpoints.dangerous_functions.ScanReportRepository") as mock_scan_repo,
        ):
            mock_repo.upsert_one = AsyncMock()
            mock_scan_repo.get_report = AsyncMock(return_value=self._make_report())

            response = dangerous_functions_client.post(
                "/dangerous-functions/llm-analysis",
                json={"target_name": long_name, "save": False, "findings": [self._make_finding("strcpy")]},
            )

        assert response.status_code == 200
        done_events = [data for event_type, data in self._parse_sse_events(response.text) if event_type == "done"]
        assert len(done_events) == 1
        assert done_events[0]["target_name"] == long_name

    def test_llm_analysis_rate_limited(self, dangerous_functions_client: Any) -> None:
        """Test that more than 10 requests per minute are rejected with 429."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        analyses = [FindingAnalysis(status="success", analysis="ok", model="test-model", elapsed_ms=1)]
        body = {"target_name": "test_model", "save": False, "findings": [self._make_finding("strcpy")]}

        with (
            patch(
                "app.api.v1.endpoints.dangerous_functions.resolve_user_llm_config",
                new=AsyncMock(return_value=self._make_llm()),
            ),
            patch(
                "app.api.v1.endpoints.dangerous_functions.stream_findings",
                new=Mock(return_value=self._stream_items(analyses)),
            ),
            patch("app.api.v1.endpoints.dangerous_functions.ScanReportRepository") as mock_scan_repo,
        ):
            mock_scan_repo.get_report = AsyncMock(return_value=self._make_report())
            for _ in range(10):
                response = dangerous_functions_client.post(
                    "/dangerous-functions/llm-analysis",
                    json=body,
                )
                assert response.status_code == 200
            response = dangerous_functions_client.post(
                "/dangerous-functions/llm-analysis",
                json=body,
            )
            assert response.status_code == 429

    def test_llm_analysis_rejects_extra_fields(self, dangerous_functions_client: Any) -> None:
        """Test that an unexpected field returns 422 (extra=forbid)."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        response = dangerous_functions_client.post(
            "/dangerous-functions/llm-analysis",
            json={
                "target_name": "test_model",
                "save": False,
                "findings": [self._make_finding("strcpy")],
                "unexpected": "x",
            },
        )
        assert response.status_code == 422


# ---------------------------------------------------------------------------
# GET /llm-results tests
# ---------------------------------------------------------------------------


class TestLLMResultsEndpoint:
    """Tests for GET /llm-results endpoint."""

    @staticmethod
    def _make_result(function_name: str = "strcpy", entrypoint: str = "0x401000") -> LLMAnalysisResult:
        from datetime import UTC, datetime

        return LLMAnalysisResult(
            target_name="test_model",
            function_name=function_name,
            containing_function="main",
            entrypoint=entrypoint,
            status="success",
            analysis="Analysis text",
            error="",
            model_name="test-model",
            elapsed_ms=42,
            created_at=datetime(2026, 1, 1, tzinfo=UTC),
            modified_at=datetime(2026, 1, 2, tzinfo=UTC),
        )

    def test_get_llm_results(self, dangerous_functions_client: Any) -> None:
        """Test retrieving stored results for a target."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        with patch("app.api.v1.endpoints.dangerous_functions.LLMResultRepository") as mock_repo:
            mock_repo.get_for_target = AsyncMock(return_value=[self._make_result()])

            response = dangerous_functions_client.get("/dangerous-functions/llm-results?target_name=test_model")

        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        payload = data["data"]
        assert payload["target_name"] == "test_model"
        assert payload["count"] == 1
        assert payload["results"][0] == {
            "function_name": "strcpy",
            "containing_function": "main",
            "entrypoint": "0x401000",
            "status": "success",
            "analysis": "Analysis text",
            "error": "",
            "model_name": "test-model",
            "elapsed_ms": 42,
            "is_vulnerability": None,
            "confidence": "",
            "verdict": "",
            "modified_at": "2026-01-02T00:00:00+00:00",
        }

    def test_get_llm_results_empty(self, dangerous_functions_client: Any) -> None:
        """Test that an empty result set is a valid success."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        with patch("app.api.v1.endpoints.dangerous_functions.LLMResultRepository") as mock_repo:
            mock_repo.get_for_target = AsyncMock(return_value=[])

            response = dangerous_functions_client.get("/dangerous-functions/llm-results?target_name=test_model")

        assert response.status_code == 200
        payload = response.json()["data"]
        assert payload["count"] == 0
        assert payload["results"] == []

    def test_get_llm_results_requires_auth(self, dangerous_functions_client: Any) -> None:
        """Test that the endpoint requires authentication (mocked dependency raises)."""
        from fastapi import HTTPException

        def raise_unauthenticated() -> None:
            raise HTTPException(status_code=401, detail="Not authenticated")

        set_dependency_override(dangerous_functions_client, get_current_active_user, raise_unauthenticated)
        response = dangerous_functions_client.get("/dangerous-functions/llm-results?target_name=test_model")
        assert response.status_code == 401

    def test_get_llm_results_missing_target_name(self, dangerous_functions_client: Any) -> None:
        """Test 422 when the target_name query parameter is missing."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)
        response = dangerous_functions_client.get("/dangerous-functions/llm-results")
        assert response.status_code == 422


# ---------------------------------------------------------------------------
# Scan report persistence tests
# ---------------------------------------------------------------------------


class TestScanReportPersistence:
    """The scan endpoint must persist its report for later retrieval."""

    def _scan_with_functions(self, dangerous_functions_client: Any) -> Any:
        from unittest.mock import Mock

        mock_func = Mock()
        mock_func.function_name = "my_func"
        mock_func.entrypoint = "0x401000"
        mock_func.tokens = "strcpy(dst, src); return 0;"
        mock_func.user_id = 1

        mock_model = Mock()
        mock_model.model_name = "test_model"
        mock_model.user_id = 1

        with (
            patch("app.api.v1.endpoints.dangerous_functions.ModelRepository") as mock_ml,
            patch("app.api.v1.endpoints.dangerous_functions.FunctionRepository") as mock_func_repo,
        ):
            mock_ml.get = AsyncMock(return_value=mock_model)
            mock_func_repo.get_functions = AsyncMock(return_value=[mock_func])
            return dangerous_functions_client.post(
                "/dangerous-functions/scan",
                json={"modelName": "test_model"},
            )

    def test_scan_persists_report(self, dangerous_functions_client: Any) -> None:
        """A successful scan saves its report via ScanReportRepository."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        with patch("app.api.v1.endpoints.dangerous_functions.ScanReportRepository") as mock_repo:
            mock_repo.save_report = AsyncMock()
            response = self._scan_with_functions(dangerous_functions_client)

        assert response.status_code == 200
        assert mock_repo.save_report.await_count == 1
        saved = mock_repo.save_report.await_args_list[0].args[0]
        assert saved["model_name"] == "test_model"
        assert saved["total_found"] >= 1

    def test_scan_succeeds_when_persistence_fails(self, dangerous_functions_client: Any) -> None:
        """A persistence failure must not fail the scan request."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        with patch("app.api.v1.endpoints.dangerous_functions.ScanReportRepository") as mock_repo:
            mock_repo.save_report = AsyncMock(side_effect=Exception("db down"))
            response = self._scan_with_functions(dangerous_functions_client)

        assert response.status_code == 200
        assert response.json()["data"]["total_found"] >= 1


# ---------------------------------------------------------------------------
# GET /scan-results tests
# ---------------------------------------------------------------------------


class TestGetScanResultsEndpoint:
    """Tests for GET /scan-results endpoint."""

    @staticmethod
    def _make_row(target_name: str = "test_model") -> Mock:
        from datetime import UTC, datetime

        row = Mock()
        row.target_name = target_name
        row.total_functions_scanned = 12
        row.total_found = 2
        row.critical_count = 1
        row.high_count = 1
        row.medium_count = 0
        row.low_count = 0
        row.results_json = (
            '[{"function_name": "strcpy", "containing_function": "main", '
            '"entrypoint": "0x401000", "category": "Buffer Overflow", '
            '"severity": "High", "cwe": "CWE-120", "description": "d", '
            '"safe_alternative": "strlcpy", "usage_context": ["strcpy(a, b);"], '
            '"containing_function_code": "void main() {}"}]'
        )
        row.modified_at = datetime(2026, 1, 2, 12, 0, 0, tzinfo=UTC)
        return row

    def test_get_scan_results(self, dangerous_functions_client: Any) -> None:
        """Test retrieving a stored scan report."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        with patch("app.api.v1.endpoints.dangerous_functions.ScanReportRepository") as mock_repo:
            mock_repo.get_report = AsyncMock(return_value=self._make_row())
            response = dangerous_functions_client.get("/dangerous-functions/scan-results?target_name=test_model")

        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        payload = data["data"]
        assert payload["model_name"] == "test_model"
        assert payload["total_functions_scanned"] == 12
        assert payload["total_found"] == 2
        assert payload["critical_count"] == 1
        assert payload["high_count"] == 1
        assert len(payload["results"]) == 1
        assert payload["results"][0]["function_name"] == "strcpy"
        assert payload["modified_at"] == "2026-01-02T12:00:00+00:00"

    def test_get_scan_results_empty(self, dangerous_functions_client: Any) -> None:
        """Test that a target with no stored report returns a null data payload."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        with patch("app.api.v1.endpoints.dangerous_functions.ScanReportRepository") as mock_repo:
            mock_repo.get_report = AsyncMock(return_value=None)
            response = dangerous_functions_client.get("/dangerous-functions/scan-results?target_name=test_model")

        assert response.status_code == 200
        body = response.json()
        assert body["success"] is True
        assert body["data"] is None

    def test_get_scan_results_requires_auth(self, dangerous_functions_client: Any) -> None:
        """Test that the endpoint requires authentication (mocked dependency raises)."""
        from fastapi import HTTPException

        def raise_unauthenticated() -> None:
            raise HTTPException(status_code=401, detail="Not authenticated")

        set_dependency_override(dangerous_functions_client, get_current_active_user, raise_unauthenticated)
        response = dangerous_functions_client.get("/dangerous-functions/scan-results?target_name=test_model")
        assert response.status_code == 401

    def test_get_scan_results_missing_target_name(self, dangerous_functions_client: Any) -> None:
        """Test 422 when the target_name query parameter is missing."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)
        response = dangerous_functions_client.get("/dangerous-functions/scan-results")
        assert response.status_code == 422


# ---------------------------------------------------------------------------
# DELETE /scan-results tests
# ---------------------------------------------------------------------------


class TestDeleteScanResultsEndpoint:
    """Tests for DELETE /scan-results endpoint."""

    def test_delete_scan_results(self, dangerous_functions_client: Any) -> None:
        """Test deleting a stored scan report also deletes the LLM results."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        with (
            patch("app.api.v1.endpoints.dangerous_functions.ScanReportRepository") as mock_repo,
            patch("app.api.v1.endpoints.dangerous_functions.LLMResultRepository") as mock_llm_repo,
        ):
            mock_repo.delete_for_target = AsyncMock(return_value=True)
            mock_llm_repo.delete_for_target = AsyncMock(return_value=True)
            response = dangerous_functions_client.request(
                "DELETE", "/dangerous-functions/scan-results?target_name=test_model"
            )

        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        assert data["data"] == "deleted"
        mock_repo.delete_for_target.assert_awaited_once_with("test_model", 1)
        mock_llm_repo.delete_for_target.assert_awaited_once_with("test_model", 1)

    def test_delete_scan_results_no_report_but_llm(self, dangerous_functions_client: Any) -> None:
        """Test deleting a target with only LLM results still reports deleted."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        with (
            patch("app.api.v1.endpoints.dangerous_functions.ScanReportRepository") as mock_repo,
            patch("app.api.v1.endpoints.dangerous_functions.LLMResultRepository") as mock_llm_repo,
        ):
            mock_repo.delete_for_target = AsyncMock(return_value=False)
            mock_llm_repo.delete_for_target = AsyncMock(return_value=True)
            response = dangerous_functions_client.request(
                "DELETE", "/dangerous-functions/scan-results?target_name=test_model"
            )

        assert response.status_code == 200
        assert response.json()["data"] == "deleted"
        mock_repo.delete_for_target.assert_awaited_once_with("test_model", 1)
        mock_llm_repo.delete_for_target.assert_awaited_once_with("test_model", 1)

    def test_delete_scan_results_not_found(self, dangerous_functions_client: Any) -> None:
        """Test deleting a target with no stored report or LLM results is still a success."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        with (
            patch("app.api.v1.endpoints.dangerous_functions.ScanReportRepository") as mock_repo,
            patch("app.api.v1.endpoints.dangerous_functions.LLMResultRepository") as mock_llm_repo,
        ):
            mock_repo.delete_for_target = AsyncMock(return_value=False)
            mock_llm_repo.delete_for_target = AsyncMock(return_value=False)
            response = dangerous_functions_client.request(
                "DELETE", "/dangerous-functions/scan-results?target_name=test_model"
            )

        assert response.status_code == 200
        assert response.json()["data"] == "not_found"

    def test_delete_scan_results_requires_auth(self, dangerous_functions_client: Any) -> None:
        """Test that the endpoint requires authentication (mocked dependency raises)."""
        from fastapi import HTTPException

        def raise_unauthenticated() -> None:
            raise HTTPException(status_code=401, detail="Not authenticated")

        set_dependency_override(dangerous_functions_client, get_current_active_user, raise_unauthenticated)
        response = dangerous_functions_client.request(
            "DELETE", "/dangerous-functions/scan-results?target_name=test_model"
        )
        assert response.status_code == 401

    def test_delete_scan_results_missing_target_name(self, dangerous_functions_client: Any) -> None:
        """Test 422 when the target_name query parameter is missing."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)
        response = dangerous_functions_client.request("DELETE", "/dangerous-functions/scan-results")
        assert response.status_code == 422


# ---------------------------------------------------------------------------
# DELETE /llm-results tests
# ---------------------------------------------------------------------------


class TestDeleteLlmResultsEndpoint:
    """Tests for DELETE /llm-results endpoint."""

    def test_delete_llm_results(self, dangerous_functions_client: Any) -> None:
        """Test deleting stored LLM results does not touch the scan report."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        with (
            patch("app.api.v1.endpoints.dangerous_functions.ScanReportRepository") as mock_repo,
            patch("app.api.v1.endpoints.dangerous_functions.LLMResultRepository") as mock_llm_repo,
        ):
            mock_repo.delete_for_target = AsyncMock(return_value=True)
            mock_llm_repo.delete_for_target = AsyncMock(return_value=True)
            response = dangerous_functions_client.request(
                "DELETE", "/dangerous-functions/llm-results?target_name=test_model"
            )

        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        assert data["data"] == "deleted"
        mock_llm_repo.delete_for_target.assert_awaited_once_with("test_model", 1)
        mock_repo.delete_for_target.assert_not_awaited()

    def test_delete_llm_results_not_found(self, dangerous_functions_client: Any) -> None:
        """Test deleting a target with no stored LLM results is still a success."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        with patch("app.api.v1.endpoints.dangerous_functions.LLMResultRepository") as mock_llm_repo:
            mock_llm_repo.delete_for_target = AsyncMock(return_value=False)
            response = dangerous_functions_client.request(
                "DELETE", "/dangerous-functions/llm-results?target_name=test_model"
            )

        assert response.status_code == 200
        assert response.json()["data"] == "not_found"

    def test_delete_llm_results_requires_auth(self, dangerous_functions_client: Any) -> None:
        """Test that the endpoint requires authentication (mocked dependency raises)."""
        from fastapi import HTTPException

        def raise_unauthenticated() -> None:
            raise HTTPException(status_code=401, detail="Not authenticated")

        set_dependency_override(dangerous_functions_client, get_current_active_user, raise_unauthenticated)
        response = dangerous_functions_client.request(
            "DELETE", "/dangerous-functions/llm-results?target_name=test_model"
        )
        assert response.status_code == 401

    def test_delete_llm_results_missing_target_name(self, dangerous_functions_client: Any) -> None:
        """Test 422 when the target_name query parameter is missing."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)
        response = dangerous_functions_client.request("DELETE", "/dangerous-functions/llm-results")
        assert response.status_code == 422


# ---------------------------------------------------------------------------
# POST /taint-analysis tests
# ---------------------------------------------------------------------------


class TestTaintAnalysisEndpoint:
    """Tests for POST /taint-analysis endpoint."""

    def test_taint_analysis_success(self, dangerous_functions_client: Any) -> None:
        """Test successful taint analysis returns the report in a success envelope."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        mock_binary = Mock()
        mock_binary.id = 1
        mock_binary.uploaded_by = 1

        mock_report = Mock()
        mock_report.total_tainted_callers = 2
        mock_report.sink_function = "vuln_func"
        mock_report.to_dict.return_value = {
            "binary_id": 1,
            "sink_function": "vuln_func",
            "dangerous_function": "strcpy",
            "containing_function": "vuln_func",
            "total_tainted_callers": 2,
            "entry_points_reaching_sink": ["main"],
            "input_receivers_reaching_sink": [],
            "tainted_callers": [
                {
                    "function_name": "main",
                    "entrypoint": "0x401000",
                    "depth": 2,
                    "call_count": 1,
                    "is_entry_point": True,
                    "is_input_receiver": False,
                },
                {
                    "function_name": "mid",
                    "entrypoint": "0x402000",
                    "depth": 1,
                    "call_count": 1,
                    "is_entry_point": False,
                    "is_input_receiver": False,
                },
            ],
            "paths": [["main", "mid", "vuln_func"]],
            "max_depth": 16,
        }

        with (
            patch(
                "app.api.v1.endpoints.dangerous_functions.BinaryRepository.get",
                new_callable=AsyncMock,
                return_value=mock_binary,
            ),
            patch(
                "app.api.v1.endpoints.dangerous_functions.TaintAnalysisService.analyze",
                new_callable=AsyncMock,
                return_value=mock_report,
            ) as mock_analyze,
        ):
            response = dangerous_functions_client.post(
                "/dangerous-functions/taint-analysis",
                json={
                    "binaryId": 1,
                    "function_name": "strcpy",
                    "containing_function": "vuln_func",
                },
            )

        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        assert data["data"]["sink_function"] == "vuln_func"
        assert data["data"]["total_tainted_callers"] == 2
        assert "taint analysis complete" in data["message"].lower()
        mock_analyze.assert_awaited_once_with(
            binary_id=1,
            function_name="strcpy",
            containing_function="vuln_func",
        )

    def test_taint_analysis_binary_not_found(self, dangerous_functions_client: Any) -> None:
        """Test taint analysis with a nonexistent binary returns 404."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        with patch(
            "app.api.v1.endpoints.dangerous_functions.BinaryRepository.get",
            new_callable=AsyncMock,
            return_value=None,
        ):
            response = dangerous_functions_client.post(
                "/dangerous-functions/taint-analysis",
                json={"binaryId": 999, "function_name": "strcpy"},
            )

        assert response.status_code == 404
        assert "not found" in response.json()["detail"].lower()

    def test_taint_analysis_not_owner(self, dangerous_functions_client: Any) -> None:
        """Test taint analysis on a binary owned by another user returns 403."""
        # make_mock_user() returns a user with id=1; the binary is owned by id=2.
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        mock_binary = Mock()
        mock_binary.id = 1
        mock_binary.uploaded_by = 2  # owned by a different user

        with patch(
            "app.api.v1.endpoints.dangerous_functions.BinaryRepository.get",
            new_callable=AsyncMock,
            return_value=mock_binary,
        ):
            response = dangerous_functions_client.post(
                "/dangerous-functions/taint-analysis",
                json={"binaryId": 1, "function_name": "strcpy"},
            )

        assert response.status_code == 403

    def test_taint_analysis_sink_not_in_binary(self, dangerous_functions_client: Any) -> None:
        """Test taint analysis with a sink not in the binary returns 404."""
        from app.services.taint_analysis_service import TaintSinkNotFoundError

        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        mock_binary = Mock()
        mock_binary.id = 1
        mock_binary.uploaded_by = 1

        with (
            patch(
                "app.api.v1.endpoints.dangerous_functions.BinaryRepository.get",
                new_callable=AsyncMock,
                return_value=mock_binary,
            ),
            patch(
                "app.api.v1.endpoints.dangerous_functions.TaintAnalysisService.analyze",
                new_callable=AsyncMock,
                side_effect=TaintSinkNotFoundError("missing_func", 1),
            ),
        ):
            response = dangerous_functions_client.post(
                "/dangerous-functions/taint-analysis",
                json={
                    "binaryId": 1,
                    "function_name": "strcpy",
                    "containing_function": "missing_func",
                },
            )

        assert response.status_code == 404
        assert "missing_func" in response.json()["detail"]

    def test_taint_analysis_missing_binary_id(self, dangerous_functions_client: Any) -> None:
        """Test taint analysis without binaryId returns 422."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        response = dangerous_functions_client.post(
            "/dangerous-functions/taint-analysis",
            json={"function_name": "strcpy"},
        )

        assert response.status_code == 422

    def test_taint_analysis_missing_function_name(self, dangerous_functions_client: Any) -> None:
        """Test taint analysis without function_name returns 422."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        response = dangerous_functions_client.post(
            "/dangerous-functions/taint-analysis",
            json={"binaryId": 1},
        )

        assert response.status_code == 422

    def test_taint_analysis_rejects_extra_fields(self, dangerous_functions_client: Any) -> None:
        """Test taint analysis with an unexpected field returns 422 (extra=forbid)."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        response = dangerous_functions_client.post(
            "/dangerous-functions/taint-analysis",
            json={"binaryId": 1, "function_name": "strcpy", "unexpected": "x"},
        )

        assert response.status_code == 422

    def test_taint_analysis_requires_auth(self, dangerous_functions_client: Any) -> None:
        """Test that the endpoint requires authentication (mocked dependency raises)."""
        from fastapi import HTTPException

        def raise_unauthenticated() -> None:
            raise HTTPException(status_code=401, detail="Not authenticated")

        set_dependency_override(dangerous_functions_client, get_current_active_user, raise_unauthenticated)
        response = dangerous_functions_client.post(
            "/dangerous-functions/taint-analysis",
            json={"binaryId": 1, "function_name": "strcpy"},
        )
        assert response.status_code == 401


# ---------------------------------------------------------------------------
# POST /taint-analysis/batch tests
# ---------------------------------------------------------------------------


class TestTaintBatchAnalysisEndpoint:
    """Tests for POST /taint-analysis/batch and its persistence."""

    @staticmethod
    def _make_mock_binary() -> Mock:
        mock_binary = Mock()
        mock_binary.id = 1
        mock_binary.name = "test.bin"
        mock_binary.uploaded_by = 1
        return mock_binary

    @staticmethod
    def _make_result(
        function_name: str = "strcpy",
        containing_function: str = "vuln_func",
        status: str = "success",
        user_impacted: bool = True,
        error: str = "",
    ) -> dict[str, Any]:
        """Build a flat batch result dict in the shape analyze_many returns."""
        return {
            "binary_id": 1,
            "function_name": function_name,
            "containing_function": containing_function,
            "sink_function": containing_function,
            "status": status,
            "user_impacted": user_impacted,
            "total_tainted_callers": 1 if status == "success" else 0,
            "entry_points_reaching_sink": ["main"] if status == "success" else [],
            "input_receivers_reaching_sink": [],
            "tainted_callers": [],
            "paths": [["main", containing_function]] if status == "success" else [],
            "error": error,
        }

    def test_batch_success(self, dangerous_functions_client: Any) -> None:
        """Test a successful batch returns per-finding results plus a summary."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        success_result = self._make_result()
        error_result = self._make_result(
            function_name="gets",
            containing_function="missing_func",
            status="error",
            user_impacted=False,
            error="Sink function 'missing_func' not found in binary 1",
        )

        with (
            patch(
                "app.api.v1.endpoints.dangerous_functions.BinaryRepository.get",
                new_callable=AsyncMock,
                return_value=self._make_mock_binary(),
            ),
            patch(
                "app.api.v1.endpoints.dangerous_functions.TaintAnalysisService.analyze_many",
                new_callable=AsyncMock,
                return_value=[success_result, error_result],
            ) as mock_analyze_many,
            patch(
                "app.api.v1.endpoints.dangerous_functions.ScanReportRepository"
            ) as mock_repo,
        ):
            mock_repo.update_taint_results = AsyncMock(return_value=True)
            response = dangerous_functions_client.post(
                "/dangerous-functions/taint-analysis/batch",
                json={
                    "binaryId": 1,
                    "findings": [
                        {"function_name": "strcpy", "containing_function": "vuln_func"},
                        {"function_name": "gets", "containing_function": "missing_func"},
                    ],
                },
            )

        assert response.status_code == 200
        body = response.json()
        assert body["success"] is True
        data = body["data"]
        assert data["binary_id"] == 1
        assert len(data["findings"]) == 2
        assert data["findings"][0]["status"] == "success"
        assert data["findings"][1]["status"] == "error"
        assert data["summary"] == {
            "total": 2,
            "succeeded": 1,
            "failed": 1,
            "user_impacted_count": 1,
        }
        assert "batch taint analysis complete" in body["message"].lower()
        assert "1/2 succeeded" in body["message"]
        mock_analyze_many.assert_awaited_once_with(
            binary_id=1,
            findings=[
                {"function_name": "strcpy", "containing_function": "vuln_func"},
                {"function_name": "gets", "containing_function": "missing_func"},
            ],
        )
        # Results are persisted on the binary's stored scan report.
        mock_repo.update_taint_results.assert_awaited_once_with(
            target_name="test.bin",
            taint_results=data["findings"],
            user_id=1,
        )

    def test_batch_binary_not_found(self, dangerous_functions_client: Any) -> None:
        """Test batch taint analysis with a nonexistent binary returns 404."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        with patch(
            "app.api.v1.endpoints.dangerous_functions.BinaryRepository.get",
            new_callable=AsyncMock,
            return_value=None,
        ):
            response = dangerous_functions_client.post(
                "/dangerous-functions/taint-analysis/batch",
                json={
                    "binaryId": 999,
                    "findings": [{"function_name": "strcpy"}],
                },
            )

        assert response.status_code == 404
        assert "not found" in response.json()["detail"].lower()

    def test_batch_not_owner(self, dangerous_functions_client: Any) -> None:
        """Test batch taint analysis on a binary owned by another user returns 403."""
        # make_mock_user() returns a user with id=1; the binary is owned by id=2.
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        mock_binary = self._make_mock_binary()
        mock_binary.uploaded_by = 2  # owned by a different user

        with patch(
            "app.api.v1.endpoints.dangerous_functions.BinaryRepository.get",
            new_callable=AsyncMock,
            return_value=mock_binary,
        ):
            response = dangerous_functions_client.post(
                "/dangerous-functions/taint-analysis/batch",
                json={
                    "binaryId": 1,
                    "findings": [{"function_name": "strcpy"}],
                },
            )

        assert response.status_code == 403

    def test_batch_missing_binary_id(self, dangerous_functions_client: Any) -> None:
        """Test batch taint analysis without binaryId returns 422."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        response = dangerous_functions_client.post(
            "/dangerous-functions/taint-analysis/batch",
            json={"findings": [{"function_name": "strcpy"}]},
        )

        assert response.status_code == 422

    def test_batch_empty_findings(self, dangerous_functions_client: Any) -> None:
        """Test batch taint analysis with an empty findings list returns 422."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        response = dangerous_functions_client.post(
            "/dangerous-functions/taint-analysis/batch",
            json={"binaryId": 1, "findings": []},
        )

        assert response.status_code == 422

    def test_batch_rejects_extra_fields(self, dangerous_functions_client: Any) -> None:
        """Test batch taint analysis with an unexpected field returns 422 (extra=forbid)."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        response = dangerous_functions_client.post(
            "/dangerous-functions/taint-analysis/batch",
            json={
                "binaryId": 1,
                "findings": [{"function_name": "strcpy"}],
                "unexpected": "x",
            },
        )

        assert response.status_code == 422

    def test_batch_persistence_failure_is_non_fatal(self, dangerous_functions_client: Any) -> None:
        """Test that a persistence failure still returns the analysis results."""
        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        with (
            patch(
                "app.api.v1.endpoints.dangerous_functions.BinaryRepository.get",
                new_callable=AsyncMock,
                return_value=self._make_mock_binary(),
            ),
            patch(
                "app.api.v1.endpoints.dangerous_functions.TaintAnalysisService.analyze_many",
                new_callable=AsyncMock,
                return_value=[self._make_result()],
            ),
            patch(
                "app.api.v1.endpoints.dangerous_functions.ScanReportRepository"
            ) as mock_repo,
        ):
            mock_repo.update_taint_results = AsyncMock(side_effect=SQLAlchemyError("boom"))
            response = dangerous_functions_client.post(
                "/dangerous-functions/taint-analysis/batch",
                json={
                    "binaryId": 1,
                    "findings": [{"function_name": "strcpy", "containing_function": "vuln_func"}],
                },
            )

        assert response.status_code == 200
        body = response.json()
        assert body["success"] is True
        assert body["data"]["summary"]["succeeded"] == 1

    def test_batch_requires_auth(self, dangerous_functions_client: Any) -> None:
        """Test that the endpoint requires authentication (mocked dependency raises)."""
        from fastapi import HTTPException

        def raise_unauthenticated() -> None:
            raise HTTPException(status_code=401, detail="Not authenticated")

        set_dependency_override(dangerous_functions_client, get_current_active_user, raise_unauthenticated)
        response = dangerous_functions_client.post(
            "/dangerous-functions/taint-analysis/batch",
            json={
                "binaryId": 1,
                "findings": [{"function_name": "strcpy"}],
            },
        )
        assert response.status_code == 401

    def test_get_scan_results_includes_stored_taint_results(self, dangerous_functions_client: Any) -> None:
        """Test GET /scan-results decodes the stored taint_json into taint_results."""
        from datetime import UTC, datetime

        set_dependency_override(dangerous_functions_client, get_current_active_user, make_mock_user)

        row = Mock()
        row.target_name = "test.bin"
        row.total_functions_scanned = 10
        row.total_found = 1
        row.critical_count = 0
        row.high_count = 1
        row.medium_count = 0
        row.low_count = 0
        row.results_json = "[]"
        row.taint_json = json.dumps([self._make_result()])
        row.modified_at = datetime(2026, 1, 2, 12, 0, 0, tzinfo=UTC)

        with patch("app.api.v1.endpoints.dangerous_functions.ScanReportRepository") as mock_repo:
            mock_repo.get_report = AsyncMock(return_value=row)
            response = dangerous_functions_client.get(
                "/dangerous-functions/scan-results?target_name=test.bin"
            )

        assert response.status_code == 200
        payload = response.json()["data"]
        assert len(payload["taint_results"]) == 1
        assert payload["taint_results"][0]["function_name"] == "strcpy"
        assert payload["taint_results"][0]["user_impacted"] is True


# ---------------------------------------------------------------------------
# Ownership scoping (real DB) tests
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture(scope="module", autouse=True)
async def dangerous_report_db_lifecycle() -> AsyncGenerator[None, None]:
    """Initialize and cleanup in-memory databases for ownership-scoping tests."""
    await init_async_databases()

    target_tables = DB_TABLE_MAP.get("intelligence")
    if target_tables and "intelligence" in async_engines:
        async with async_engines["intelligence"].begin() as conn:
            await conn.run_sync(Base.metadata.drop_all, tables=target_tables)
            await conn.run_sync(Base.metadata.create_all, tables=target_tables)

    yield
    await dispose_async_engines()


@pytest_asyncio.fixture
async def fresh_dangerous_report_table() -> AsyncGenerator[None, None]:
    """Drop and recreate the dangerous scan report table before each test."""
    target_tables = DB_TABLE_MAP.get("intelligence")
    if target_tables and "intelligence" in async_engines:
        async with async_engines["intelligence"].begin() as conn:
            await conn.run_sync(Base.metadata.drop_all, tables=target_tables)
            await conn.run_sync(Base.metadata.create_all, tables=target_tables)
    yield


class TestOwnershipScoping:
    """One user must not be able to read or delete another user's stored report.

    These tests exercise the real ScanReportRepository against the test
    database (no repository mocks), so the SQL-level ownership scoping is
    verified end to end.
    """

    def _scan_as_user(self, client: Any, user_id: int) -> None:
        """Run a scan as the given user, persisting a report owned by that user."""
        set_dependency_override(client, get_current_active_user, lambda: make_mock_user(user_id=user_id))

        mock_func = make_mock_function("my_func", "0x401000", "strcpy(buf, src);", owner_id=user_id)
        mock_model = make_mock_model("shared_target", owner_id=user_id)

        with (
            patch("app.api.v1.endpoints.dangerous_functions.ModelRepository") as mock_ml,
            patch("app.api.v1.endpoints.dangerous_functions.FunctionRepository") as mock_func_repo,
        ):
            mock_ml.get = AsyncMock(return_value=mock_model)
            mock_func_repo.get_functions = AsyncMock(return_value=[mock_func])
            response = client.post("/dangerous-functions/scan", json={"modelName": "shared_target"})

        assert response.status_code == 200

    def test_owner_can_read_own_report(
        self, dangerous_functions_client: Any, fresh_dangerous_report_table: None
    ) -> None:
        """The owner can retrieve their own stored report."""
        self._scan_as_user(dangerous_functions_client, user_id=1)

        set_dependency_override(
            dangerous_functions_client, get_current_active_user, lambda: make_mock_user(user_id=1)
        )
        response = dangerous_functions_client.get("/dangerous-functions/scan-results?target_name=shared_target")
        assert response.status_code == 200
        payload = response.json()["data"]
        assert payload is not None
        assert payload["model_name"] == "shared_target"
        assert payload["total_found"] >= 1

    def test_other_user_cannot_read_report(
        self, dangerous_functions_client: Any, fresh_dangerous_report_table: None
    ) -> None:
        """A different user cannot retrieve another user's stored report."""
        self._scan_as_user(dangerous_functions_client, user_id=1)

        set_dependency_override(
            dangerous_functions_client, get_current_active_user, lambda: make_mock_user(user_id=2)
        )
        response = dangerous_functions_client.get("/dangerous-functions/scan-results?target_name=shared_target")
        assert response.status_code == 200
        body = response.json()
        assert body["success"] is True
        assert body["data"] is None

    def test_other_user_cannot_delete_report(
        self, dangerous_functions_client: Any, fresh_dangerous_report_table: None
    ) -> None:
        """A different user cannot delete another user's stored report."""
        self._scan_as_user(dangerous_functions_client, user_id=1)

        set_dependency_override(
            dangerous_functions_client, get_current_active_user, lambda: make_mock_user(user_id=2)
        )
        response = dangerous_functions_client.request(
            "DELETE", "/dangerous-functions/scan-results?target_name=shared_target"
        )
        assert response.status_code == 200
        assert response.json()["data"] == "not_found"

        # The owner's report must still be intact.
        set_dependency_override(
            dangerous_functions_client, get_current_active_user, lambda: make_mock_user(user_id=1)
        )
        response = dangerous_functions_client.get("/dangerous-functions/scan-results?target_name=shared_target")
        assert response.json()["data"] is not None

    def test_owner_can_delete_own_report(
        self, dangerous_functions_client: Any, fresh_dangerous_report_table: None
    ) -> None:
        """The owner can delete their own stored report."""
        self._scan_as_user(dangerous_functions_client, user_id=1)

        set_dependency_override(
            dangerous_functions_client, get_current_active_user, lambda: make_mock_user(user_id=1)
        )
        response = dangerous_functions_client.request(
            "DELETE", "/dangerous-functions/scan-results?target_name=shared_target"
        )
        assert response.status_code == 200
        assert response.json()["data"] == "deleted"

        response = dangerous_functions_client.get("/dangerous-functions/scan-results?target_name=shared_target")
        assert response.json()["data"] is None

    def test_scan_persists_report_under_scanner_ownership(
        self, dangerous_functions_client: Any, fresh_dangerous_report_table: None
    ) -> None:
        """A scan by user 2 persists the report under user 2's ownership."""
        self._scan_as_user(dangerous_functions_client, user_id=2)

        # User 2 sees the report; user 1 does not.
        set_dependency_override(
            dangerous_functions_client, get_current_active_user, lambda: make_mock_user(user_id=2)
        )
        response = dangerous_functions_client.get("/dangerous-functions/scan-results?target_name=shared_target")
        assert response.json()["data"] is not None

        set_dependency_override(
            dangerous_functions_client, get_current_active_user, lambda: make_mock_user(user_id=1)
        )
        response = dangerous_functions_client.get("/dangerous-functions/scan-results?target_name=shared_target")
        assert response.json()["data"] is None
