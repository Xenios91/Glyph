"""Web UI endpoints for Glyph application.

Serves HTML templates for the browser-based interface, including pages
for model management, predictions, configuration, binary upload, and
user authentication.
"""

import types
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from loguru import logger
from sqlalchemy import exc
from sqlalchemy.ext.asyncio import AsyncSession

import app._version as _version
from app.api.types import ACCEPT_TYPE
from app.auth.credential_verification import LoginBlockedError, verify_login
from app.auth.dependencies import (
    assert_owned,
    can_access,
    get_current_active_user,
    get_db,
    get_jwt_handler,
    get_optional_user,
)
from app.auth.jwt_handler import JWTHandler
from app.config.settings import MAX_CPU_CORES, get_settings
from app.core.rate_limiter import LOGIN_LIMIT, REGISTER_LIMIT, limiter
from app.database.function_repository import FunctionRepository
from app.database.llm_user_config_repository import resolve_user_llm_config
from app.database.model_repository import ModelRepository
from app.database.models import User
from app.database.prediction_repository import PredictionRepository
from app.database.repository import RefreshTokenRepository, UserRepository
from app.processing.task_management import TaskManager
from app.services.prediction_service import PredictionService
from app.templates import templates
from app.utils.common import (
    MODEL_FUNCTION_NOT_FOUND_PLACEHOLDER,
    build_prediction_details_response,
    format_code,
)

router = APIRouter()


@router.get("/", response_model=None)
async def home(
    request: Request,
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> JSONResponse | HTMLResponse:
    """Loads the homepage of Glyph"""
    accept = request.headers.get("Accept", "")
    if ACCEPT_TYPE not in accept:
        return JSONResponse(content={"version": _version.__version__})

    return templates.TemplateResponse(request, "main.html", {"title": "Glyph", "user": current_user})


@router.get("/config")
async def config(request: Request, current_user: Annotated[User, Depends(get_current_active_user)]) -> HTMLResponse:
    """Loads the configuration page of Glyph"""
    settings = get_settings()
    return templates.TemplateResponse(
        request,
        "config.html",
        {
            "title": "Glyph - Configuration",
            "max_cpu_cores": MAX_CPU_CORES,
            "current_cpu_cores": settings.cpu_cores,
            "current_max_file_size": settings.max_file_size_mb,
            "user": current_user,
        },
    )


@router.get("/error")
async def error_page(request: Request, type: str | None = None) -> HTMLResponse:
    """Displays errors using the templates system."""
    message = "Uh oh! An unknown error has occurred"

    if type == "uploadError":
        message = (
            "Uh oh! It looks like the binary file is not of type ELF. "
            "If it's PE don't worry, we are working on implementing PE capabilities."
        )

    return templates.TemplateResponse(request, "error.html", {"title": "Glyph - Error", "message": message})


@router.get("/getModels", response_model=None)
async def get_list_models(
    request: Request,
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> dict[str, list[str]] | HTMLResponse:
    """Handles a GET request to obtain all models available"""
    models: list[str] = sorted(await ModelRepository.get_models_list_for_user(current_user.id))
    accept = request.headers.get("Accept", "")

    if ACCEPT_TYPE not in accept:
        return {"models": models}

    # Owner-scoped: only this user's active tasks are exposed. The previous
    # call to TaskManager.get_all_status() leaked every other user's active
    # task UUIDs and statuses to any authenticated user
    # (SECURITY_AUDIT.md finding 11).
    models_status: dict[str, str] = TaskManager.get_status_for_user(current_user.id)
    for model in models:
        models_status[model] = "complete"

    return templates.TemplateResponse(
        request,
        "get_models.html",
        {"title": "Models List", "models": models_status, "user": current_user},
    )


@router.get("/getSymbols", response_model=None)
async def get_symbols(
    request: Request,
    current_user: Annotated[User, Depends(get_current_active_user)],
    model_name: Annotated[str, Query()],
) -> dict[str, Any] | HTMLResponse:
    """Obtain functions for a specific model"""
    model_name = model_name.strip()

    if not model_name:
        raise HTTPException(status_code=400, detail="model_name must be a non-empty string")

    functions = await FunctionRepository.get_functions(model_name)
    # Scope to rows the current user may access (own + legacy/unowned).
    functions = [f for f in functions if can_access(f, current_user)]

    accept = request.headers.get("Accept", "")

    if ACCEPT_TYPE not in accept:
        return {
            "model_name": model_name,
            "functions": [
                {
                    "id": f.id,
                    "function_name": f.function_name,
                    "entrypoint": f.entrypoint,
                    "tokens": f.tokens,
                }
                for f in functions
            ],
        }

    return templates.TemplateResponse(
        request,
        "get_symbols.html",
        {
            "title": f"Glyph - Model: {model_name}",
            "model_name": model_name,
            "bin_name": model_name,
            "functions": functions,
            "user": current_user,
        },
    )


@router.get("/getFunction", response_model=None)
async def get_function(
    request: Request,
    current_user: Annotated[User, Depends(get_current_active_user)],
    model_name: Annotated[str, Query()],
    function_name: Annotated[str, Query()],
    binary_id: Annotated[int | None, Query()] = None,
) -> dict[str, Any] | HTMLResponse:
    """Display details for a single function from a model or binary.

    When the function is not stored in the model ``functions`` table and a
    ``binary_id`` is provided, falls back to the raw decompiled functions
    stored in the ``binary_functions`` table.
    """
    model_name = model_name.strip()
    function_name = function_name.strip()

    if not model_name:
        raise HTTPException(status_code=400, detail="model_name must be a non-empty string")
    if not function_name:
        raise HTTPException(status_code=400, detail="function_name must be a non-empty string")

    binary_name: str | None = None

    function_info = await FunctionRepository.get(model_name, function_name)
    if function_info is not None:
        assert_owned(function_info, current_user, "function")
        tokens = format_code(getattr(function_info, "tokens", ""))
        source_label = "Model"
        token_title = "Function Tokens"
        back_href = "/getSymbols"
        result_id = function_info.id
        result_name = function_info.function_name
        result_entrypoint = function_info.entrypoint
        result_raw_tokens = function_info.tokens
    elif binary_id is not None:
        from app.database.binary_repository import BinaryRepository

        binary = await BinaryRepository.get(binary_id)
        if binary is None:
            raise HTTPException(status_code=404, detail="Function not found")
        # Binary uses `uploaded_by` (not `user_id`), so `assert_owned` cannot
        # enforce ownership here; check it explicitly.
        if binary.uploaded_by is not None and binary.uploaded_by != current_user.id:
            raise HTTPException(status_code=404, detail="Function not found")

        binary_functions = await BinaryRepository.get_functions(binary_id)
        match = next((fn for fn in binary_functions if fn.function_name == function_name), None)
        if match is None:
            raise HTTPException(status_code=404, detail="Function not found")

        tokens = format_code(match.raw_code or "")
        source_label = "Binary"
        token_title = "Decompiled Code"
        back_href = f"/binary/{binary_id}"
        binary_name = binary.name
        result_id = match.id
        result_name = match.function_name
        result_entrypoint = match.entrypoint
        result_raw_tokens = match.raw_code
    else:
        raise HTTPException(status_code=404, detail="Function not found")

    accept = request.headers.get("Accept", "")
    if ACCEPT_TYPE in accept:
        return templates.TemplateResponse(
            request,
            "get_function.html",
            {
                "title": f"Glyph - Function: {function_name}",
                "model_name": model_name,
                "function_name": function_name,
                "tokens": tokens,
                "source_label": source_label,
                "token_title": token_title,
                "back_href": back_href,
                "binary_name": binary_name,
                "binary_id": binary_id,
                "user": current_user,
            },
        )

    return {
        "id": result_id,
        "function_name": result_name,
        "entrypoint": result_entrypoint,
        "tokens": result_raw_tokens,
    }


@router.get("/getPredictions", response_model=None)
async def get_list_predictions(
    request: Request,
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> dict[str, list[dict[str, Any]]] | HTMLResponse:
    """Obtain all predictions available"""
    # Lightweight metadata-only query (no BLOB deserialization), scoped to the
    # rows the current user may access (own + legacy/unowned).
    predictions = await PredictionRepository.get_predictions_metadata_for_user(current_user.id)

    accept = request.headers.get("Accept", "")

    if ACCEPT_TYPE not in accept:
        return {"predictions": predictions}

    return templates.TemplateResponse(
        request,
        "get_predictions.html",
        {"title": "Predictions List", "predictions": predictions, "user": current_user},
    )


@router.get("/getPredictionDetails", response_model=None)
async def get_prediction_details(
    request: Request,
    current_user: Annotated[User, Depends(get_current_active_user)],
    model_name: Annotated[str, Query()],
    function_name: Annotated[str, Query()],
    task_name: Annotated[str, Query()],
) -> dict[str, str] | HTMLResponse:
    """Displays specific details of a prediction"""
    model_name = model_name.strip()
    func_name = function_name.strip()
    task_name = task_name.strip()

    try:
        prediction_data, prediction_tokens = await PredictionService.get_prediction_function_details(
            task_name,
            model_name,
            func_name,
            current_user.id,
        )

        if not prediction_data:
            raise HTTPException(status_code=404, detail="Prediction not found")

        # The functions DB is keyed by the *training* binary's function names,
        # while the URL carries the *predicted* binary's function name. The
        # prediction row stores the model's predicted label (a training-binary
        # function name) under "prediction" — use it to locate the original
        # function so both binaries can be shown side by side. Fall back to
        # the URL name when the label is absent (e.g. legacy/seeded data).
        original_name = prediction_data.get("prediction") or func_name
        model_info = await FunctionRepository.get(model_name, original_name) if original_name else None

        if model_info is not None:
            assert_owned(model_info, current_user, "function")
            model_tokens = format_code(getattr(model_info, "tokens", ""))
        else:
            model_tokens = MODEL_FUNCTION_NOT_FOUND_PLACEHOLDER
        pred_owner_id = await PredictionRepository.get_owner(task_name, model_name, current_user.id)
        assert_owned(types.SimpleNamespace(user_id=pred_owner_id), current_user, "prediction")

    except HTTPException:
        raise
    except (TypeError, IndexError, KeyError) as exc:
        logger.exception("Failed to retrieve prediction details")
        raise HTTPException(status_code=400, detail="Could not retrieve details") from exc

    confidence = prediction_data.get("confidence") if prediction_data else None

    accept = request.headers.get("Accept", "")
    if ACCEPT_TYPE in accept:
        return templates.TemplateResponse(
            request,
            "prediction_function_details.html",
            {
                "title": "Glyph - Prediction Details",
                "task_name": task_name,
                "model_name": model_name,
                "function_name": func_name,
                "model_tokens": model_tokens,
                "prediction_tokens": prediction_tokens,
                "confidence": confidence,
                "user": current_user,
            },
        )

    return build_prediction_details_response(
        task_name, model_name, func_name, model_tokens, prediction_tokens, confidence
    )


@router.get("/getPrediction", response_model=None)
async def get_prediction(
    request: Request,
    current_user: Annotated[User, Depends(get_current_active_user)],
    task_name: Annotated[str, Query()],
    model_name: Annotated[str, Query()],
) -> dict[str, Any] | HTMLResponse:
    """Obtain predictions for a specific task and model"""
    prediction = await PredictionRepository.get(task_name, model_name, current_user.id)

    if prediction is None:
        raise HTTPException(status_code=404, detail="Prediction not found")

    assert_owned(prediction, current_user, "prediction")

    accept = request.headers.get("Accept", "")

    if ACCEPT_TYPE not in accept:
        return {
            "task_name": prediction.task_name,
            "model_name": prediction.model_name,
            "predictions": prediction.predictions,
        }

    return templates.TemplateResponse(
        request,
        "get_prediction.html",
        {
            "title": "Prediction Details",
            "task_name": prediction.task_name,
            "model_name": prediction.model_name,
            "prediction": {"predictions": prediction.predictions},
            "user": current_user,
        },
    )


@router.get("/getDangerousFunctions", response_model=None)
async def get_dangerous_functions_page(
    request: Request,
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> HTMLResponse:
    """Loads the dangerous function scanner page."""
    return templates.TemplateResponse(
        request,
        "get_dangerous_functions.html",
        {"title": "Glyph - Dangerous Function Scanner", "user": current_user},
    )


@router.get("/getBehavioralScan", response_model=None)
async def get_behavioral_scan_page(
    request: Request,
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> HTMLResponse:
    """Loads the behavioral scan page."""
    return templates.TemplateResponse(
        request,
        "get_behavioral_scan.html",
        {"title": "Glyph - Behavioral Scan", "user": current_user},
    )


@router.get("/login", response_model=None)
async def login_page(
    request: Request,
    current_user: Annotated[User | None, Depends(get_optional_user)],
) -> HTMLResponse | RedirectResponse:
    """Loads the login page"""
    if current_user:
        return RedirectResponse(url="/")

    return templates.TemplateResponse(request, "login.html", {"title": "Glyph - Login", "user": current_user})


@router.post("/login", response_model=None)
@limiter.limit(LOGIN_LIMIT)  # pyright: ignore[reportUnknownMemberType, reportUntypedFunctionDecorator]
async def login_submit(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    jwt_handler: Annotated[JWTHandler, Depends(get_jwt_handler)],
) -> RedirectResponse | HTMLResponse:
    """Handles login form submission (POST)."""
    content_type = request.headers.get("content-type", "")
    if "application/json" in content_type:
        body = await request.json()
    else:
        form = await request.form()
        body = dict(form)
    username = str(body.get("username", ""))
    password = str(body.get("password", ""))

    ip_address = request.client.host if request.client else None
    user_agent = request.headers.get("user-agent")

    try:
        outcome = await verify_login(
            db,
            username,
            password,
            ip_address=ip_address,
            user_agent=user_agent,
        )
    except LoginBlockedError as exc:
        return templates.TemplateResponse(
            request,
            "login.html",
            {"title": "Glyph - Login", "user": None, "login_error": str(exc)},
        )

    user = outcome.user
    if user is None:
        return templates.TemplateResponse(
            request,
            "login.html",
            {"title": "Glyph - Login", "user": None, "login_error": outcome.error or "Login failed"},
        )

    access_token = jwt_handler.create_access_token(str(user.id))
    refresh_jti = uuid.uuid4().hex
    refresh_token = jwt_handler.create_refresh_token(str(user.id), extra_claims={"jti": refresh_jti})
    await RefreshTokenRepository(db).set_current(user.id, refresh_jti)

    settings = get_settings()
    response = RedirectResponse(url="/", status_code=303)
    response.set_cookie(
        key="access_token_cookie",
        value=access_token,
        httponly=True,
        secure=settings.use_https,
        samesite="lax",
        max_age=settings.access_token_expire_minutes * 60,
    )
    response.set_cookie(
        key="refresh_token_cookie",
        value=refresh_token,
        httponly=True,
        secure=settings.use_https,
        samesite="lax",
        max_age=settings.refresh_token_expire_days * 24 * 60 * 60,
    )

    return response


@router.get("/register", response_model=None)
async def register_page(
    request: Request,
    current_user: Annotated[User | None, Depends(get_optional_user)],
) -> HTMLResponse | RedirectResponse:
    """Loads the registration page"""
    if current_user:
        return RedirectResponse(url="/")

    return templates.TemplateResponse(request, "register.html", {"title": "Glyph - Register", "user": current_user})


@router.post("/register", response_model=None)
@limiter.limit(REGISTER_LIMIT)  # pyright: ignore[reportUnknownMemberType, reportUntypedFunctionDecorator]
async def register_submit(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> RedirectResponse | HTMLResponse:
    """Handles registration form submission (POST)."""
    from app.auth.schemas import UserRegister
    from app.auth.security_logger import log_user_registration

    content_type = request.headers.get("content-type", "")
    if "application/json" in content_type:
        body = await request.json()
    else:
        form = await request.form()
        body = dict(form)

    # Validate form data using UserRegister schema for consistent validation.
    try:
        user_data = UserRegister(
            username=body.get("username", ""),
            email=body.get("email", ""),
            password=body.get("password", ""),
            full_name=body.get("full_name") or None,
        )
    except ValueError as value_error:
        return templates.TemplateResponse(
            request,
            "register.html",
            {"title": "Glyph - Register", "user": None, "register_error": str(value_error)},
        )

    username = user_data.username
    email = user_data.email
    password = user_data.password
    full_name = user_data.full_name

    user_repo = UserRepository(db)

    try:
        existing_user = await user_repo.get_by_username(username)
        if existing_user:
            return templates.TemplateResponse(
                request,
                "register.html",
                {"title": "Glyph - Register", "user": None, "register_error": "Username already registered"},
            )

        existing_email = await user_repo.get_by_email(email)
        if existing_email:
            return templates.TemplateResponse(
                request,
                "register.html",
                {"title": "Glyph - Register", "user": None, "register_error": "Email already registered"},
            )

        user = await user_repo.create_user(
            username=username,
            email=email,
            password=password,
            full_name=full_name or None,
            permissions=["read"],
        )
    except exc.IntegrityError:
        await db.rollback()
        return templates.TemplateResponse(
            request,
            "register.html",
            {"title": "Glyph - Register", "user": None, "register_error": "Username or email already registered"},
        )

    ip_address = request.client.host if request.client else None
    log_user_registration(user_id=user.id, username=username, ip_address=ip_address)

    return RedirectResponse(url="/login", status_code=303)


@router.get("/profile")
async def profile_page(
    request: Request,
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> HTMLResponse:
    """Loads the user profile page"""
    llm = await resolve_user_llm_config(current_user.id)
    return templates.TemplateResponse(
        request,
        "profile.html",
        {
            "title": "Glyph - Profile",
            "user": {
                "username": current_user.username,
                "email": current_user.email,
                "full_name": current_user.full_name,
                "created_at": current_user.created_at,
            },
            "llm_enabled": llm.enabled,
            "llm_base_url": llm.base_url,
            "llm_port": llm.port,
            "llm_api_path": llm.api_path,
            "llm_model": llm.model,
            "llm_api_key_set": bool(llm.api_key),
            "llm_timeout_seconds": f"{llm.timeout_seconds:g}",
            "llm_temperature": f"{llm.temperature:g}",
            "llm_max_concurrent": llm.max_concurrent,
        },
    )


@router.get("/binary-library")
async def binary_library_page(
    request: Request,
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> HTMLResponse:
    """Loads the binary library page for managing uploaded binaries."""
    return templates.TemplateResponse(
        request,
        "binary_library.html",
        {
            "title": "Glyph - Binary Library",
            "user": current_user,
            "current_max_file_size": get_settings().max_file_size_mb,
        },
    )


@router.get("/binary/{binary_id}")
async def binary_detail_page(
    request: Request,
    binary_id: int,
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> HTMLResponse:
    """Loads the binary detail page showing functions and metadata for a specific binary."""
    return templates.TemplateResponse(
        request,
        "binary_detail.html",
        {
            "title": "Glyph - Binary Details",
            "binary_id": binary_id,
            "user": current_user,
        },
    )


@router.get("/run-task")
async def run_task_page(
    request: Request,
    current_user: Annotated[User, Depends(get_current_active_user)],
    binary_id: Annotated[int, Query()],
    binary_name: Annotated[str, Query()],
) -> HTMLResponse:
    """Loads the task execution page for a given binary."""
    models: list[str] = sorted(await ModelRepository.get_models_list_for_user(current_user.id))
    return templates.TemplateResponse(
        request,
        "run_task.html",
        {
            "title": "Glyph - Run Task",
            "binary_id": binary_id,
            "binary_name": binary_name,
            "models": models,
            "user": current_user,
        },
    )


@router.get("/create-model")
async def create_model_page(
    request: Request,
    current_user: Annotated[User, Depends(get_current_active_user)],
    binary_id: Annotated[int | None, Query()] = None,
) -> HTMLResponse:
    """Loads the create model page for training ML models from uploaded binaries.
    Optionally pre-selects a binary via the binary_id query parameter.
    """
    return templates.TemplateResponse(
        request,
        "create_model.html",
        {"title": "Glyph - Create Model", "binary_id": binary_id, "user": current_user},
    )


@router.get("/create-prediction")
async def create_prediction_page(
    request: Request,
    current_user: Annotated[User, Depends(get_current_active_user)],
    binary_id: Annotated[int | None, Query()] = None,
) -> HTMLResponse:
    """Loads the create prediction page for running ML predictions on uploaded binaries.
    Optionally pre-selects a binary via the binary_id query parameter.
    """
    return templates.TemplateResponse(
        request,
        "create_prediction.html",
        {"title": "Glyph - Create Prediction", "binary_id": binary_id, "user": current_user},
    )


@router.get("/task-results")
async def task_results_page(
    request: Request,
    current_user: Annotated[User, Depends(get_current_active_user)],
    task_uuid: Annotated[str, Query()],
) -> HTMLResponse:
    """Loads the task results page for a given task UUID."""
    return templates.TemplateResponse(
        request,
        "task_results.html",
        {"title": "Glyph - Task Results", "task_uuid": task_uuid, "user": current_user},
    )


@router.get("/similarity-dashboard")
async def similarity_dashboard_page(
    request: Request,
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> HTMLResponse:
    """Loads the binary similarity dashboard page."""
    return templates.TemplateResponse(
        request,
        "similarity_dashboard.html",
        {"title": "Glyph - Similarity Dashboard", "user": current_user},
    )
