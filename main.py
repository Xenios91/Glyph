"""Main application entry point for Glyph.

This module creates and configures the FastAPI application instance,
registering middleware, routers, and exception handlers. It serves as
the central bootstrap for the entire Glyph binary analysis service.

Middleware classes (CSPMiddleware, RequestSizeMiddleware, CachedStaticFiles)
are defined in ``app.core.middleware`` and imported here.
"""

import os
from typing import Any
from urllib.parse import quote

from app._version import __version__
from app.api.router import api_router
from app.api.types import ACCEPT_TYPE
from app.auth.endpoints import router as auth_router
from app.core.lifespan import lifespan
from app.core.middleware import CachedStaticFiles, CSPMiddleware, RequestSizeMiddleware
from app.core.rate_limiter import limiter
from app.templates import templates
from app.utils.logging_config import setup_logging_from_config
from app.web.endpoints.web import router as web_router
from asgi_correlation_id import CorrelationIdMiddleware
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from loguru import logger
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from starlette.middleware.cors import CORSMiddleware
from starlette.middleware.gzip import GZipMiddleware

setup_logging_from_config()


def _handle_rate_limit_exceeded(request: Request, exc: Exception) -> Response:
    """Rate-limit exception handler compatible with Starlette's handler signature.

    Starlette expects handlers typed to accept ``Exception``; the slowapi
    handler only handles ``RateLimitExceeded``, so narrow internally and
    delegate to it, preserving the original 429 response behavior.
    """
    if isinstance(exc, RateLimitExceeded):
        return _rate_limit_exceeded_handler(request, exc)
    return JSONResponse({"error": "Rate limit exceeded"}, status_code=429)


def create_app() -> FastAPI:
    """Factory function that creates and configures the FastAPI application.

    Registers middleware (GZip, CORS, CSP, rate limiting, correlation ID),
    mounts static files, and includes all API and web routers.

    Returns:
        Configured FastAPI application instance.

    """
    from app.config.settings import get_settings

    settings = get_settings()

    # In production, disable the auto-generated API docs routes. Swagger UI
    # requires a relaxed CSP (inline scripts + jsdelivr, see
    # CSPMiddleware.CSP_HEADER_DOCS), so the docs must not be exposed
    # publicly (SECURITY_AUDIT.md finding 8).
    env = os.environ.get("GLYPH_ENV", os.environ.get("ENV", "development"))
    if env == "production":
        docs_kwargs: dict[str, Any] = {"docs_url": None, "redoc_url": None, "openapi_url": None}
        logger.info("API docs disabled in production (docs_url/redoc_url/openapi_url=None)")
    else:
        docs_kwargs = {}
        logger.info("API docs enabled at /docs, /redoc, /openapi.json")

    app = FastAPI(
        title="Glyph API",
        description="Binary analysis powered by machine learning",
        version=__version__,
        lifespan=lifespan,
        strict_content_type=True,
        **docs_kwargs,
    )

    app.add_middleware(GZipMiddleware, minimum_size=1000)
    logger.info("Middleware registered: GZipMiddleware")

    # Request size limit middleware
    max_body_size = settings.max_file_size_mb * 1024 * 1024
    app.add_middleware(RequestSizeMiddleware, max_size=max_body_size)
    logger.info("Middleware registered: RequestSizeMiddleware (max_size={} MB)", settings.max_file_size_mb)

    if settings.logging.request_tracing.enabled:
        from app.core.correlation_bridge import CorrelationIdBridgeMiddleware

        app.add_middleware(CorrelationIdBridgeMiddleware)
        app.add_middleware(CorrelationIdMiddleware, header_name="X-Request-ID")
        logger.info("Middleware registered: CorrelationIdMiddleware (asgi-correlation-id)")
        logger.info("Middleware registered: CorrelationIdBridgeMiddleware")
    else:
        logger.info("CorrelationIdMiddleware disabled via config")

    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, _handle_rate_limit_exceeded)
    logger.info("Rate limiter registered: slowapi")

    app.add_middleware(CSPMiddleware, use_https=settings.use_https)
    logger.info("Middleware registered: CSPMiddleware")

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[],
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "X-Request-ID"],
        allow_credentials=False,
        max_age=86400,
        expose_headers=["X-Request-ID"],
    )
    logger.info("Middleware registered: CORSMiddleware")

    try:
        app.mount("/static", CachedStaticFiles(directory="static"), name="static")
        logger.info("Static files mounted at /static with caching headers")
    except Exception as e:
        logger.warning("Static files mount failed: {}", e)

    app.include_router(auth_router)
    logger.info("Router registered: auth at /auth")

    app.include_router(api_router, prefix="/api")
    logger.info("Router registered: api at /api")

    app.include_router(web_router)
    logger.info("Router registered: web")

    # Health check endpoints
    @app.get("/health", tags=["Health"])
    async def health_check() -> JSONResponse:
        """Liveness probe for Kubernetes and other orchestrators.

        Returns:
            JSON response with status "ok".

        """
        return JSONResponse({"status": "ok"})

    @app.get("/ready", tags=["Health"])
    async def readiness_check() -> JSONResponse:
        """Readiness probe to verify application dependencies are available.

        Checks database connectivity and returns overall readiness status.

        Returns:
            JSON response with readiness status and component health.

        """
        from app.database.session_handler import get_async_session
        from sqlalchemy import text

        component_status: dict[str, str] = {}

        # Check database connectivity
        try:
            async with await get_async_session() as session:
                await session.execute(text("SELECT 1"))
            component_status["database"] = "ok"
        except Exception as e:
            # Keep the detailed exception in the log only; the /ready response
            # must not leak driver/file-path/hostname details to unauthenticated
            # callers (SECURITY_AUDIT.md finding 7).
            logger.warning("Database readiness check failed: {}", e)
            component_status["database"] = "error"

        overall = "ok" if all(v == "ok" for v in component_status.values()) else "degraded"
        return JSONResponse(
            {
                "status": overall,
                "components": component_status,
            },
        )

    return app


app = create_app()


@app.get("/favicon.ico")
async def favicon() -> FileResponse:
    """Serve the site favicon.

    Returns:
        FileResponse pointing to the favicon file.

    """
    return FileResponse("static/favicon.ico")


# Mapping of HTTP status codes to machine-readable error codes.
_STATUS_ERROR_CODE: dict[int, str] = {
    400: "BAD_REQUEST",
    401: "UNAUTHORIZED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    409: "CONFLICT",
    413: "PAYLOAD_TOO_LARGE",
    422: "VALIDATION_ERROR",
    429: "RATE_LIMITED",
    500: "INTERNAL_SERVER_ERROR",
    503: "SERVICE_UNAVAILABLE",
    507: "INSUFFICIENT_STORAGE",
}


@app.exception_handler(HTTPException)
async def http_exception_handler(
    request: Request,
    exc: HTTPException,
) -> HTMLResponse | JSONResponse | RedirectResponse:
    """Handle HTTP exceptions with appropriate response format.

    Routes 401 errors to the login page for HTML requests, returns styled
    error pages for HTML clients, and JSON error responses for API clients.

    Args:
        request: The incoming FastAPI request.
        exc: The HTTPException raised by the application.

    Returns:
        HTML error page, JSON error response, or redirect to login.

    """
    level = "WARNING" if exc.status_code >= 500 else "DEBUG"
    logger.log(level, "HTTP error {}: {}", exc.status_code, exc.detail)

    accept = request.headers.get("Accept", "")

    if exc.status_code == 401 and ACCEPT_TYPE in accept:
        redirect_path = request.url.path
        if not redirect_path.startswith("/"):
            redirect_path = "/"
        redirect_path = "/".join(segment for segment in redirect_path.split("/") if segment and segment != "..")
        if not redirect_path.startswith("/"):
            redirect_path = "/"
        redirect_url = f"/login?redirect={quote(redirect_path, safe='/')}"
        return RedirectResponse(url=redirect_url, status_code=303)

    if ACCEPT_TYPE in accept:
        return templates.TemplateResponse(
            request,
            "error.html",
            {"message": f"Error {exc.status_code}: {exc.detail}"},
            status_code=exc.status_code,
        )

    from app.utils.responses import create_error_response

    # If the endpoint already raised with a structured ErrorResponse dict as
    # the detail (the convention used across the API, e.g. INVALID_LLM_BASE_URL,
    # ACCESS_DENIED), pass it through verbatim. Re-wrapping it would clobber the
    # specific error code with the generic status-based code and stringify the
    # dict into an unreadable message.
    detail = exc.detail
    if isinstance(detail, dict) and "error" in detail and "success" in detail:
        return JSONResponse(status_code=exc.status_code, content=detail)

    error_code = _STATUS_ERROR_CODE.get(exc.status_code, "HTTP_ERROR")
    error_response = create_error_response(
        error_code=error_code,
        error_message=str(exc.detail),
    )
    return JSONResponse(
        status_code=exc.status_code,
        content=error_response.model_dump(),
    )


@app.exception_handler(Exception)
async def general_exception_handler(request: Request, exc: Exception) -> HTMLResponse | JSONResponse:
    """Handle unexpected exceptions with appropriate response format.

    Catches any unhandled exceptions and returns a generic error response
    to prevent leaking internal details to clients.

    Args:
        request: The incoming FastAPI request.
        exc: The unexpected exception.

    Returns:
        HTML error page for browser clients or JSON error for API clients.

    """
    logger.exception("Unexpected error")
    accept = request.headers.get("Accept", "")
    if ACCEPT_TYPE in accept:
        return templates.TemplateResponse(
            request,
            "error.html",
            {"message": "An unexpected error occurred. Please try again later."},
            status_code=500,
        )

    from app.utils.responses import create_error_response

    error_response = create_error_response(
        error_code="INTERNAL_SERVER_ERROR",
        error_message="An unexpected error occurred. Please try again later.",
    )
    return JSONResponse(
        status_code=500,
        content=error_response.model_dump(),
    )


def run() -> None:
    """Console-script entrypoint that starts the Glyph ASGI server.

    Invoked by the ``glyph`` console script declared in ``pyproject.toml``.
    Host and port can be overridden with the ``GLYPH_HOST`` and ``GLYPH_PORT``
    environment variables (defaults: ``0.0.0.0`` and ``8000``).

    """
    import os

    import uvicorn

    uvicorn.run(
        "main:app",
        host=os.environ.get("GLYPH_HOST", "0.0.0.0"),
        port=int(os.environ.get("GLYPH_PORT", "8000")),
    )


if __name__ == "__main__":
    run()
