"""Tests for web endpoints."""

import logging
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

from app.config.settings import LLMConfig
from fastapi.testclient import TestClient

logger = logging.getLogger(__name__)


class TestWebEndpoints:
    """Tests for web endpoint routes."""

    @patch("app.web.endpoints.web.ModelRepository")
    def test_home_json_response(self, mock_ml_repo: Any, web_client: TestClient) -> None:
        """Test home endpoint returns JSON for API clients."""
        mock_ml_repo.get_models_list = AsyncMock(return_value=set())

        response = web_client.get("/", headers={"Accept": "application/json"})

        assert response.status_code == 200
        data = response.json()
        assert "version" in data

    @patch("app.web.endpoints.web.ModelRepository")
    def test_home_html_response(self, mock_ml_repo: Any, web_client: TestClient) -> None:
        """Test home endpoint returns HTML for browsers."""
        mock_ml_repo.get_models_list = AsyncMock(return_value=set())

        response = web_client.get(
            "/",
            headers={"Accept": "text/html,application/xhtml+xml"},
        )

        assert response.status_code == 200
        assert "text/html" in response.headers.get("content-type", "")

    @patch("app.web.endpoints.web.get_settings")
    def test_config_endpoint(
        self,
        mock_get_settings: Any,
        web_client: TestClient,
    ) -> None:
        """Test config endpoint renders system settings (LLM lives on the profile page)."""
        mock_settings = Mock()
        mock_settings.cpu_cores = 4
        mock_settings.max_file_size_mb = 100
        mock_get_settings.return_value = mock_settings

        response = web_client.get(
            "/config",
            headers={"Accept": "text/html"},
        )

        assert response.status_code == 200
        assert "SYSTEM CONFIGURATION" in response.text
        assert "llm-base-url" not in response.text

    @patch("app.web.endpoints.web.resolve_user_llm_config", new_callable=AsyncMock)
    def test_profile_endpoint_renders_llm_settings(
        self,
        mock_resolve: Any,
        web_client: TestClient,
    ) -> None:
        """Test profile page renders LLM settings without leaking the API key."""
        mock_resolve.return_value = LLMConfig(api_key="sk-test-secret-key")

        response = web_client.get(
            "/profile",
            headers={"Accept": "text/html"},
        )

        assert response.status_code == 200
        assert "LLM Analysis Settings" in response.text
        assert "sk-test-secret-key" not in response.text
        assert 'value="http://localhost:11434"' in response.text
        assert 'value="llama3"' in response.text
        mock_resolve.assert_awaited_once_with(1)

    @patch("app.web.endpoints.web.resolve_user_llm_config", new_callable=AsyncMock)
    def test_profile_endpoint_llm_no_key_stored(
        self,
        mock_resolve: Any,
        web_client: TestClient,
    ) -> None:
        """Test profile page shows the no-key hint when no LLM API key is stored."""
        mock_resolve.return_value = LLMConfig()

        response = web_client.get(
            "/profile",
            headers={"Accept": "text/html"},
        )

        assert response.status_code == 200
        assert "local servers" in response.text

    def test_error_endpoint_default(self, web_client: TestClient) -> None:
        """Test error endpoint with default message."""
        response = web_client.get(
            "/error",
            headers={"Accept": "text/html"},
        )

        assert response.status_code == 200
        assert "unknown error" in response.text.lower()

    def test_error_endpoint_upload_error(self, web_client: TestClient) -> None:
        """Test error endpoint with upload error type."""
        response = web_client.get(
            "/error?type=uploadError",
            headers={"Accept": "text/html"},
        )

        assert response.status_code == 200
        assert "ELF" in response.text

    @patch("app.web.endpoints.web.ModelRepository")
    @patch("app.web.endpoints.web.TaskManager")
    def test_get_models_json_response(self, mock_task_manager: Any, mock_ml_repo: Any, web_client: TestClient) -> None:
        """Test get models endpoint returns JSON for API clients."""
        mock_ml_repo.get_models_list_for_user = AsyncMock(return_value=["model1", "model2"])
        mock_task_manager.get_status_for_user.return_value = {}

        response = web_client.get(
            "/getModels",
            headers={"Accept": "application/json"},
        )

        assert response.status_code == 200
        data = response.json()
        assert "models" in data
        assert set(data["models"]) == {"model1", "model2"}

    @patch("app.web.endpoints.web.ModelRepository")
    @patch("app.web.endpoints.web.TaskManager")
    def test_get_models_html_response(self, mock_task_manager: Any, mock_ml_repo: Any, web_client: TestClient) -> None:
        """Test get models endpoint returns HTML for browsers."""
        mock_ml_repo.get_models_list_for_user = AsyncMock(return_value=["model1", "model2"])
        mock_task_manager.get_status_for_user.return_value = {}

        response = web_client.get(
            "/getModels",
            headers={"Accept": "text/html"},
        )

        assert response.status_code == 200

    @patch("app.web.endpoints.web.PredictionRepository")
    def test_get_predictions_json_response(self, mock_pred_repo: Any, web_client: TestClient) -> None:
        """Test get predictions endpoint returns JSON for API clients."""
        mock_pred_repo.get_predictions_metadata_for_user = AsyncMock(return_value=[])

        response = web_client.get(
            "/getPredictions",
            headers={"Accept": "application/json"},
        )

        assert response.status_code == 200
        data = response.json()
        assert "predictions" in data

    @patch("app.web.endpoints.web.PredictionRepository")
    def test_get_predictions_html_response(self, mock_pred_repo: Any, web_client: TestClient) -> None:
        """Test get predictions endpoint returns HTML for browsers."""
        mock_pred_repo.get_predictions_metadata_for_user = AsyncMock(return_value=[])

        response = web_client.get(
            "/getPredictions",
            headers={"Accept": "text/html"},
        )

        assert response.status_code == 200

    @patch("app.services.prediction_service.PredictionRepository")
    @patch("app.web.endpoints.web.PredictionRepository")
    @patch("app.web.endpoints.web.FunctionRepository")
    def test_get_prediction_details_json_success(
        self,
        mock_func_repo: Any,
        mock_pred_repo: Any,
        mock_service_pred_repo: Any,
        web_client: TestClient,
    ) -> None:
        """Test get prediction details returns JSON on success."""
        mock_model_info = Mock()
        mock_model_info.model_name = "test_model"
        mock_model_info.function_name = "test_func"
        mock_model_info.entrypoint = "0x1000"
        mock_model_info.tokens = "test tokens"
        mock_model_info.user_id = 1
        mock_func_repo.get = AsyncMock(return_value=mock_model_info)
        mock_pred_repo.get_owner = AsyncMock(return_value=1)
        mock_service_pred_repo.get_prediction_function = AsyncMock(
            return_value={
                "tokens": "prediction tokens",
            },
        )

        response = web_client.get(
            "/getPredictionDetails",
            params={
                "model_name": "test_model",
                "function_name": "test_func",
                "task_name": "test_task",
            },
            headers={"Accept": "application/json"},
        )

        assert response.status_code == 200
        data = response.json()
        assert "task_name" in data
        assert "model_name" in data

    @patch("app.services.prediction_service.PredictionRepository")
    @patch("app.web.endpoints.web.PredictionRepository")
    @patch("app.web.endpoints.web.FunctionRepository")
    def test_get_prediction_details_model_function_not_found(
        self,
        mock_func_repo: Any,
        mock_pred_repo: Any,
        mock_service_pred_repo: Any,
        web_client: TestClient,
    ) -> None:
        """Test get prediction details returns 200 with a placeholder when the model function is missing.

        The model function lookup is optional - the predicted binary may not be
        the (or the same as) the binary used during model training, so the
        function may not exist in the functions DB. Prediction details should
        still be displayed with a placeholder in place of the model tokens.
        """
        mock_func_repo.get = AsyncMock(return_value=None)
        mock_pred_repo.get_owner = AsyncMock(return_value=1)
        mock_service_pred_repo.get_prediction_function = AsyncMock(
            return_value={
                "tokens": "prediction tokens",
            },
        )

        response = web_client.get(
            "/getPredictionDetails",
            params={
                "model_name": "test_model",
                "function_name": "test_func",
                "task_name": "test_task",
            },
            headers={"Accept": "application/json"},
        )

        assert response.status_code == 200
        data = response.json()
        assert "Model function not found" in data["model_tokens"]
        assert "prediction tokens" in data["prediction_tokens"]

    @patch("app.services.prediction_service.PredictionRepository")
    @patch("app.web.endpoints.web.PredictionRepository")
    @patch("app.web.endpoints.web.FunctionRepository")
    def test_get_prediction_details_prediction_not_found(
        self,
        mock_func_repo: Any,
        mock_pred_repo: Any,
        mock_service_pred_repo: Any,
        web_client: TestClient,
    ) -> None:
        """Test get prediction details returns 404 when prediction not found."""
        mock_model_info = Mock()
        mock_model_info.tokens = "test tokens"
        mock_func_repo.get = AsyncMock(return_value=mock_model_info)
        mock_service_pred_repo.get_prediction_function = AsyncMock(return_value=None)

        response = web_client.get(
            "/getPredictionDetails",
            params={
                "model_name": "test_model",
                "function_name": "test_func",
                "task_name": "test_task",
            },
            headers={"Accept": "application/json"},
        )

        assert response.status_code == 404

    @patch("app.web.endpoints.web.PredictionRepository")
    def test_get_prediction_json_response(self, mock_pred_repo: Any, web_client: TestClient) -> None:
        """Test get prediction returns JSON for API clients."""
        mock_prediction = Mock()
        mock_prediction.task_name = "test_task"
        mock_prediction.model_name = "test_model"
        mock_prediction.predictions = []
        mock_prediction.user_id = 1
        mock_pred_repo.get = AsyncMock(return_value=mock_prediction)

        response = web_client.get(
            "/getPrediction",
            params={"task_name": "test_task", "model_name": "test_model"},
            headers={"Accept": "application/json"},
        )

        assert response.status_code == 200
        data = response.json()
        assert "task_name" in data
        assert "model_name" in data

    @patch("app.web.endpoints.web.PredictionRepository")
    def test_get_prediction_html_response(self, mock_pred_repo: Any, web_client: TestClient) -> None:
        """Test get prediction returns HTML for browsers."""
        mock_prediction = Mock()
        mock_prediction.task_name = "test_task"
        mock_prediction.model_name = "test_model"
        mock_prediction.predictions = []
        mock_prediction.user_id = 1
        mock_pred_repo.get = AsyncMock(return_value=mock_prediction)

        response = web_client.get(
            "/getPrediction",
            params={"task_name": "test_task", "model_name": "test_model"},
            headers={"Accept": "text/html"},
        )

        assert response.status_code == 200

    @patch("app.web.endpoints.web.PredictionRepository")
    def test_get_prediction_not_found(self, mock_pred_repo: Any, web_client: TestClient) -> None:
        """Test get prediction returns 404 when not found."""
        mock_pred_repo.get = AsyncMock(return_value=None)

        response = web_client.get(
            "/getPrediction",
            params={"task_name": "missing", "model_name": "missing"},
            headers={"Accept": "application/json"},
        )

        assert response.status_code == 404

    @patch("app.services.prediction_service.PredictionRepository")
    @patch("app.web.endpoints.web.PredictionRepository")
    @patch("app.web.endpoints.web.FunctionRepository")
    def test_get_prediction_details_html_response(
        self,
        mock_func_repo: Any,
        mock_pred_repo: Any,
        mock_service_pred_repo: Any,
        web_client: TestClient,
    ) -> None:
        """Test get prediction details returns HTML for browsers."""
        mock_model_info = Mock()
        mock_model_info.tokens = "test tokens"
        mock_model_info.user_id = 1
        mock_func_repo.get = AsyncMock(return_value=mock_model_info)
        mock_pred_repo.get_owner = AsyncMock(return_value=1)
        mock_service_pred_repo.get_prediction_function = AsyncMock(
            return_value={
                "tokens": "prediction tokens",
            },
        )

        response = web_client.get(
            "/getPredictionDetails",
            params={
                "model_name": "test_model",
                "function_name": "test_func",
                "task_name": "test_task",
            },
            headers={"Accept": "text/html"},
        )

        assert response.status_code == 200
        assert "text/html" in response.headers.get("content-type", "")

    @patch("app.services.prediction_service.PredictionRepository")
    @patch("app.web.endpoints.web.PredictionRepository")
    @patch("app.web.endpoints.web.FunctionRepository")
    def test_get_prediction_details_type_error(
        self,
        mock_func_repo: Any,
        mock_pred_repo: Any,
        mock_service_pred_repo: Any,
        web_client: TestClient,
    ) -> None:
        """Test get prediction details returns 400 on TypeError."""
        mock_func_repo.get = AsyncMock(side_effect=TypeError("bad data"))
        mock_pred_repo.get_owner = AsyncMock(return_value=1)
        mock_service_pred_repo.get_prediction_function = AsyncMock(
            return_value={"tokens": "prediction tokens"},
        )

        response = web_client.get(
            "/getPredictionDetails",
            params={
                "model_name": "test_model",
                "function_name": "test_func",
                "task_name": "test_task",
            },
            headers={"Accept": "application/json"},
        )

        assert response.status_code == 400

    @patch("app.services.prediction_service.PredictionRepository")
    @patch("app.web.endpoints.web.PredictionRepository")
    @patch("app.web.endpoints.web.FunctionRepository")
    def test_get_prediction_details_lookup_by_predicted_label(
        self,
        mock_func_repo: Any,
        mock_pred_repo: Any,
        mock_service_pred_repo: Any,
        web_client: TestClient,
    ) -> None:
        """The original function is looked up by the predicted label, not the URL name.

        When the predicted binary differs from the training binary, the URL
        carries the predicted binary's function name while the functions DB is
        keyed by the training binary's name. The prediction row stores the
        model's predicted label (a training-binary name) under "prediction".
        The endpoint must use that label to locate the original function so
        both binaries can be shown side by side.
        """
        mock_model_info = Mock()
        mock_model_info.tokens = "original training tokens"
        mock_model_info.user_id = 1
        mock_func_repo.get = AsyncMock(return_value=mock_model_info)
        mock_pred_repo.get_owner = AsyncMock(return_value=1)
        # The prediction row carries a label that differs from the URL name.
        mock_service_pred_repo.get_prediction_function = AsyncMock(
            return_value={
                "tokens": "predicted binary tokens",
                "prediction": "original_func_name",
            },
        )

        response = web_client.get(
            "/getPredictionDetails",
            params={
                "model_name": "test_model",
                "function_name": "predicted_func_name",
                "task_name": "test_task",
            },
            headers={"Accept": "application/json"},
        )

        assert response.status_code == 200
        data = response.json()
        # The original function tokens (looked up by label) are returned.
        assert "original training tokens" in data["model_tokens"]
        assert "predicted binary tokens" in data["prediction_tokens"]
        # The lookup used the predicted label, not the URL function name.
        mock_func_repo.get.assert_awaited_once_with("test_model", "original_func_name")

    def test_dangerous_functions_page(self, web_client: TestClient) -> None:
        """Test dangerous functions page loads."""
        response = web_client.get(
            "/getDangerousFunctions",
            headers={"Accept": "text/html"},
        )
        assert response.status_code == 200

    @patch("app.web.endpoints.web.resolve_user_llm_config", new_callable=AsyncMock)
    def test_profile_page(self, mock_resolve: Any, web_client: TestClient) -> None:
        """Test profile page loads."""
        mock_resolve.return_value = LLMConfig()
        response = web_client.get(
            "/profile",
            headers={"Accept": "text/html"},
        )
        assert response.status_code == 200

    def test_binary_library_page(self, web_client: TestClient) -> None:
        """Test binary library page loads."""
        response = web_client.get(
            "/binary-library",
            headers={"Accept": "text/html"},
        )
        assert response.status_code == 200

    def test_binary_detail_page(self, web_client: TestClient) -> None:
        """Test binary detail page loads."""
        response = web_client.get(
            "/binary/42",
            headers={"Accept": "text/html"},
        )
        assert response.status_code == 200

    @patch("app.web.endpoints.web.ModelRepository")
    def test_run_task_page(self, mock_ml_repo: Any, web_client: TestClient) -> None:
        """Test run task page loads."""
        mock_ml_repo.get_models_list_for_user = AsyncMock(return_value=["model1"])
        response = web_client.get(
            "/run-task",
            params={"binary_id": 1, "binary_name": "test.bin"},
            headers={"Accept": "text/html"},
        )
        assert response.status_code == 200

    def test_create_model_page(self, web_client: TestClient) -> None:
        """Test create model page loads."""
        response = web_client.get(
            "/create-model",
            params={"binary_id": 1},
            headers={"Accept": "text/html"},
        )
        assert response.status_code == 200

    def test_create_prediction_page(self, web_client: TestClient) -> None:
        """Test create prediction page loads."""
        response = web_client.get(
            "/create-prediction",
            params={"binary_id": 1},
            headers={"Accept": "text/html"},
        )
        assert response.status_code == 200

    def test_task_results_page(self, web_client: TestClient) -> None:
        """Test task results page loads."""
        response = web_client.get(
            "/task-results",
            params={"task_uuid": "test-uuid"},
            headers={"Accept": "text/html"},
        )
        assert response.status_code == 200

    def test_similarity_dashboard_page(self, web_client: TestClient) -> None:
        """Test similarity dashboard page loads."""
        response = web_client.get(
            "/similarity-dashboard",
            headers={"Accept": "text/html"},
        )
        assert response.status_code == 200

    # Tests for login/register pages (need separate client without auth override)
    def test_login_page_shows_login_form(self) -> None:
        """Test login page shows form when not authenticated."""
        from app.auth.dependencies import get_optional_user
        from app.web.endpoints.web import router as web_router
        from fastapi import FastAPI
        from fastapi.staticfiles import StaticFiles

        app = FastAPI()
        app.include_router(web_router)
        app.dependency_overrides[get_optional_user] = lambda: None
        try:
            app.mount("/static", StaticFiles(directory="static"), name="static")
        except Exception as exc:
            logger.debug("Failed to mount static files: %s", exc)

        with TestClient(app) as test_client:
            response = test_client.get(
                "/login",
                headers={"Accept": "text/html"},
            )
            assert response.status_code == 200
            assert "text/html" in response.headers.get("content-type", "")

    def test_login_page_redirects_when_authenticated(self) -> None:
        """Test login page redirects to home when already authenticated."""
        from app.auth.dependencies import get_optional_user
        from app.web.endpoints.web import router as web_router
        from fastapi import FastAPI

        app = FastAPI()
        app.include_router(web_router)

        mock_user = Mock()
        mock_user.id = 1
        mock_user.username = "testuser"
        app.dependency_overrides[get_optional_user] = lambda: mock_user

        with TestClient(app) as test_client:
            response = test_client.get(
                "/login",
                headers={"Accept": "text/html"},
                follow_redirects=False,
            )
            assert response.status_code == 307

    def test_register_page_shows_form(self) -> None:
        """Test register page shows form when not authenticated."""
        from app.auth.dependencies import get_optional_user
        from app.web.endpoints.web import router as web_router
        from fastapi import FastAPI
        from fastapi.staticfiles import StaticFiles

        app = FastAPI()
        app.include_router(web_router)
        app.dependency_overrides[get_optional_user] = lambda: None
        try:
            app.mount("/static", StaticFiles(directory="static"), name="static")
        except Exception as exc:
            logger.debug("Failed to mount static files: %s", exc)

        with TestClient(app) as test_client:
            response = test_client.get(
                "/register",
                headers={"Accept": "text/html"},
            )
            assert response.status_code == 200
            assert "text/html" in response.headers.get("content-type", "")

    def test_register_page_redirects_when_authenticated(self) -> None:
        """Test register page redirects when already authenticated."""
        from app.auth.dependencies import get_optional_user
        from app.web.endpoints.web import router as web_router
        from fastapi import FastAPI

        app = FastAPI()
        app.include_router(web_router)

        mock_user = Mock()
        mock_user.id = 1
        mock_user.username = "testuser"
        app.dependency_overrides[get_optional_user] = lambda: mock_user

        with TestClient(app) as test_client:
            response = test_client.get(
                "/register",
                headers={"Accept": "text/html"},
                follow_redirects=False,
            )
            assert response.status_code == 307

    # Tests for login POST handler (lines 283-331)
    @patch("app.web.endpoints.web.RefreshTokenRepository")
    @patch("app.web.endpoints.web.get_settings")
    def test_login_submit_success(
        self,
        mock_get_settings: Any,
        mock_refresh_repo_cls: Any,
    ) -> None:
        """Test successful login with form data."""
        mock_refresh_repo_cls.return_value.set_current = AsyncMock()

        from app.auth.dependencies import get_db, get_jwt_handler, get_optional_user
        from app.web.endpoints.web import router as web_router
        from fastapi import FastAPI
        from fastapi.staticfiles import StaticFiles

        mock_settings = Mock()
        mock_settings.use_https = False
        mock_settings.access_token_expire_minutes = 30
        mock_settings.refresh_token_expire_days = 7
        mock_get_settings.return_value = mock_settings

        mock_jwt = Mock()
        mock_jwt.create_access_token = Mock(return_value="access_token_value")
        mock_jwt.create_refresh_token = Mock(return_value="refresh_token_value")

        mock_db = AsyncMock()

        async def mock_db_gen():
            yield mock_db

        mock_user = Mock()
        mock_user.id = 1
        mock_user.is_active = True
        with patch("app.auth.credential_verification.UserRepository") as mock_user_repo_cls:
            mock_user_repo = Mock()
            mock_user_repo.verify_credentials = AsyncMock(return_value=mock_user)
            mock_user_repo_cls.return_value = mock_user_repo

            app = FastAPI()
            app.include_router(web_router)
            app.dependency_overrides[get_optional_user] = lambda: None
            app.dependency_overrides[get_db] = mock_db_gen
            app.dependency_overrides[get_jwt_handler] = lambda: mock_jwt
            try:
                app.mount("/static", StaticFiles(directory="static"), name="static")
            except Exception as exc:
                logger.debug("Failed to mount static files: %s", exc)

            with TestClient(app) as test_client:
                response = test_client.post(
                    "/login",
                    data={"username": "testuser", "password": "testpass"},
                    follow_redirects=False,
                )
                assert response.status_code == 303

    @patch("app.web.endpoints.web.RefreshTokenRepository")
    @patch("app.web.endpoints.web.get_settings")
    def test_login_submit_json_body(
        self,
        mock_get_settings: Any,
        mock_refresh_repo_cls: Any,
    ) -> None:
        """Test successful login with JSON body."""
        mock_refresh_repo_cls.return_value.set_current = AsyncMock()

        from app.auth.dependencies import get_db, get_jwt_handler, get_optional_user
        from app.web.endpoints.web import router as web_router
        from fastapi import FastAPI
        from fastapi.staticfiles import StaticFiles

        mock_settings = Mock()
        mock_settings.use_https = False
        mock_settings.access_token_expire_minutes = 30
        mock_settings.refresh_token_expire_days = 7
        mock_get_settings.return_value = mock_settings

        mock_jwt = Mock()
        mock_jwt.create_access_token = Mock(return_value="access_token_value")
        mock_jwt.create_refresh_token = Mock(return_value="refresh_token_value")

        mock_db = AsyncMock()

        async def mock_db_gen():
            yield mock_db

        mock_user = Mock()
        mock_user.id = 1
        mock_user.is_active = True
        with patch("app.auth.credential_verification.UserRepository") as mock_user_repo_cls:
            mock_user_repo = Mock()
            mock_user_repo.verify_credentials = AsyncMock(return_value=mock_user)
            mock_user_repo_cls.return_value = mock_user_repo

            app = FastAPI()
            app.include_router(web_router)
            app.dependency_overrides[get_optional_user] = lambda: None
            app.dependency_overrides[get_db] = mock_db_gen
            app.dependency_overrides[get_jwt_handler] = lambda: mock_jwt
            try:
                app.mount("/static", StaticFiles(directory="static"), name="static")
            except Exception as exc:
                logger.debug("Failed to mount static files: %s", exc)

            with TestClient(app) as test_client:
                response = test_client.post(
                    "/login",
                    json={"username": "testuser", "password": "testpass"},
                    follow_redirects=False,
                )
                assert response.status_code == 303

    def test_login_submit_invalid_credentials(self) -> None:
        """Test login with invalid credentials returns error page."""
        from app.auth.dependencies import get_db, get_jwt_handler, get_optional_user
        from app.web.endpoints.web import router as web_router
        from fastapi import FastAPI
        from fastapi.staticfiles import StaticFiles

        mock_jwt = Mock()
        mock_db = AsyncMock()

        async def mock_db_gen():
            yield mock_db

        with patch("app.auth.credential_verification.UserRepository") as mock_user_repo_cls:
            mock_user_repo = Mock()
            mock_user_repo.verify_credentials = AsyncMock(return_value=None)
            mock_user_repo_cls.return_value = mock_user_repo

            app = FastAPI()
            app.include_router(web_router)
            app.dependency_overrides[get_optional_user] = lambda: None
            app.dependency_overrides[get_db] = mock_db_gen
            app.dependency_overrides[get_jwt_handler] = lambda: mock_jwt
            try:
                app.mount("/static", StaticFiles(directory="static"), name="static")
            except Exception as exc:
                logger.debug("Failed to mount static files: %s", exc)

            with TestClient(app) as test_client:
                response = test_client.post(
                    "/login",
                    data={"username": "testuser", "password": "wrongpass"},
                )
                assert response.status_code == 200
                assert "Incorrect username or password" in response.text

    def test_login_submit_inactive_user(self) -> None:
        """Test login with inactive user returns error page."""
        from app.auth.dependencies import get_db, get_jwt_handler, get_optional_user
        from app.web.endpoints.web import router as web_router
        from fastapi import FastAPI
        from fastapi.staticfiles import StaticFiles

        mock_jwt = Mock()
        mock_db = AsyncMock()

        async def mock_db_gen():
            yield mock_db

        mock_user = Mock()
        mock_user.id = 1
        mock_user.is_active = False
        with patch("app.auth.credential_verification.UserRepository") as mock_user_repo_cls:
            mock_user_repo = Mock()
            mock_user_repo.verify_credentials = AsyncMock(return_value=mock_user)
            mock_user_repo_cls.return_value = mock_user_repo

            app = FastAPI()
            app.include_router(web_router)
            app.dependency_overrides[get_optional_user] = lambda: None
            app.dependency_overrides[get_db] = mock_db_gen
            app.dependency_overrides[get_jwt_handler] = lambda: mock_jwt
            try:
                app.mount("/static", StaticFiles(directory="static"), name="static")
            except Exception as exc:
                logger.debug("Failed to mount static files: %s", exc)

            with TestClient(app) as test_client:
                response = test_client.post(
                    "/login",
                    data={"username": "testuser", "password": "testpass"},
                )
                assert response.status_code == 200
                assert "User account is disabled" in response.text

    # Tests for register POST handler (lines 360-406)
    def test_register_submit_success(self) -> None:
        """Test successful registration redirects to login."""
        from app.auth.dependencies import get_db, get_optional_user
        from app.web.endpoints.web import router as web_router
        from fastapi import FastAPI
        from fastapi.staticfiles import StaticFiles

        mock_db = AsyncMock()

        async def mock_db_gen():
            yield mock_db

        mock_user = Mock()
        mock_user.id = 1
        with patch("app.web.endpoints.web.UserRepository") as mock_user_repo_cls:
            mock_user_repo = Mock()
            mock_user_repo.get_by_username = AsyncMock(return_value=None)
            mock_user_repo.get_by_email = AsyncMock(return_value=None)
            mock_user_repo.create_user = AsyncMock(return_value=mock_user)
            mock_user_repo_cls.return_value = mock_user_repo

            app = FastAPI()
            app.include_router(web_router)
            app.dependency_overrides[get_optional_user] = lambda: None
            app.dependency_overrides[get_db] = mock_db_gen
            try:
                app.mount("/static", StaticFiles(directory="static"), name="static")
            except Exception as exc:
                logger.debug("Failed to mount static files: %s", exc)

            with TestClient(app) as test_client:
                response = test_client.post(
                    "/register",
                    data={
                        "username": "newuser",
                        "email": "new@example.com",
                        "password": "testpass",
                        "full_name": "New User",
                    },
                    follow_redirects=False,
                )
                assert response.status_code == 303

    def test_register_submit_json_body(self) -> None:
        """Test successful registration with JSON body."""
        from app.auth.dependencies import get_db, get_optional_user
        from app.web.endpoints.web import router as web_router
        from fastapi import FastAPI
        from fastapi.staticfiles import StaticFiles

        mock_db = AsyncMock()

        async def mock_db_gen():
            yield mock_db

        mock_user = Mock()
        mock_user.id = 1
        with patch("app.web.endpoints.web.UserRepository") as mock_user_repo_cls:
            mock_user_repo = Mock()
            mock_user_repo.get_by_username = AsyncMock(return_value=None)
            mock_user_repo.get_by_email = AsyncMock(return_value=None)
            mock_user_repo.create_user = AsyncMock(return_value=mock_user)
            mock_user_repo_cls.return_value = mock_user_repo

            app = FastAPI()
            app.include_router(web_router)
            app.dependency_overrides[get_optional_user] = lambda: None
            app.dependency_overrides[get_db] = mock_db_gen
            try:
                app.mount("/static", StaticFiles(directory="static"), name="static")
            except Exception as exc:
                logger.debug("Failed to mount static files: %s", exc)

            with TestClient(app) as test_client:
                response = test_client.post(
                    "/register",
                    json={
                        "username": "newuser",
                        "email": "new@example.com",
                        "password": "testpass",
                        "full_name": "New User",
                    },
                    follow_redirects=False,
                )
                assert response.status_code == 303

    def test_register_submit_username_exists(self) -> None:
        """Test registration with existing username returns error."""
        from app.auth.dependencies import get_db, get_optional_user
        from app.web.endpoints.web import router as web_router
        from fastapi import FastAPI
        from fastapi.staticfiles import StaticFiles

        mock_db = AsyncMock()

        async def mock_db_gen():
            yield mock_db

        with patch("app.web.endpoints.web.UserRepository") as mock_user_repo_cls:
            mock_user_repo = Mock()
            mock_user_repo.get_by_username = AsyncMock(return_value=Mock())
            mock_user_repo_cls.return_value = mock_user_repo

            app = FastAPI()
            app.include_router(web_router)
            app.dependency_overrides[get_optional_user] = lambda: None
            app.dependency_overrides[get_db] = mock_db_gen
            try:
                app.mount("/static", StaticFiles(directory="static"), name="static")
            except Exception as exc:
                logger.debug("Failed to mount static files: %s", exc)

            with TestClient(app) as test_client:
                response = test_client.post(
                    "/register",
                    data={
                        "username": "existing",
                        "email": "new@example.com",
                        "password": "testpass",
                    },
                )
                # Template returns 200 with register.html (error passed but not rendered server-side)
                assert response.status_code == 200
                assert "REGISTER" in response.text

    def test_register_submit_email_exists(self) -> None:
        """Test registration with existing email returns error."""
        from app.auth.dependencies import get_db, get_optional_user
        from app.web.endpoints.web import router as web_router
        from fastapi import FastAPI
        from fastapi.staticfiles import StaticFiles

        mock_db = AsyncMock()

        async def mock_db_gen():
            yield mock_db

        with patch("app.web.endpoints.web.UserRepository") as mock_user_repo_cls:
            mock_user_repo = Mock()
            mock_user_repo.get_by_username = AsyncMock(return_value=None)
            mock_user_repo.get_by_email = AsyncMock(return_value=Mock())
            mock_user_repo_cls.return_value = mock_user_repo

            app = FastAPI()
            app.include_router(web_router)
            app.dependency_overrides[get_optional_user] = lambda: None
            app.dependency_overrides[get_db] = mock_db_gen
            try:
                app.mount("/static", StaticFiles(directory="static"), name="static")
            except Exception as exc:
                logger.debug("Failed to mount static files: %s", exc)

            with TestClient(app) as test_client:
                response = test_client.post(
                    "/register",
                    data={
                        "username": "newuser",
                        "email": "existing@example.com",
                        "password": "testpass",
                    },
                )
                # Template returns 200 with register.html (error passed but not rendered server-side)
                assert response.status_code == 200
                assert "REGISTER" in response.text
