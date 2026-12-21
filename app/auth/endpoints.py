"""Authentication endpoints for Glyph."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import exc
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.credential_verification import REASON_ACCOUNT_DISABLED, LoginBlockedError, verify_login
from app.auth.dependencies import get_current_active_user, get_db, get_jwt_handler
from app.auth.jwt_handler import DecodeError, InvalidTokenError, JWTHandler
from app.auth.schemas import (
    APIKeyCreate,
    APIKeyResponse,
    APIKeyWithSecret,
    ChangePassword,
    RefreshTokenRequest,
    TokenResponse,
    UserRegister,
    UserResponse,
    UserUpdate,
)
from app.auth.security_logger import (
    log_api_key_created,
    log_api_key_deleted,
    log_logout,
    log_password_change,
    log_suspicious_activity,
    log_token_refresh,
    log_user_registration,
)
from app.config.settings import get_settings
from app.core.rate_limiter import (
    LOGIN_LIMIT,
    PASSWORD_CHANGE_LIMIT,
    REFRESH_LIMIT,
    REGISTER_LIMIT,
    limiter,
)
from app.database.models import User
from app.database.repository import APIKeyRepository, RefreshTokenRepository, UserRepository

router = APIRouter(prefix="/auth", tags=["authentication"])


@router.post("/register", status_code=status.HTTP_201_CREATED)
@limiter.limit(REGISTER_LIMIT)  # pyright: ignore[reportUnknownMemberType, reportUntypedFunctionDecorator]
async def register(
    request: Request,
    user_data: UserRegister,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> UserResponse:
    """Register a new user.

    Args:
        request: FastAPI request object
        user_data: User registration data
        db: Database session

    Returns:
        Created user information

    Raises:
        HTTPException: If username or email already exists

    """
    user_repo = UserRepository(db)

    try:
        existing_user = await user_repo.get_by_username(user_data.username)
        if existing_user:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Username already registered")

        existing_email = await user_repo.get_by_email(user_data.email)
        if existing_email:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Email already registered")

        user = await user_repo.create_user(
            username=user_data.username,
            email=user_data.email,
            password=user_data.password,
            full_name=user_data.full_name,
            permissions=["read"],
        )
    except exc.IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Username or email already registered")

    ip_address = request.client.host if request.client else None
    log_user_registration(user_id=user.id, username=user_data.username, ip_address=ip_address)

    return UserResponse.model_validate(user)


@router.post("/token")
@limiter.limit(LOGIN_LIMIT)  # pyright: ignore[reportUnknownMemberType, reportUntypedFunctionDecorator]
async def login(
    request: Request,
    form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
    db: Annotated[AsyncSession, Depends(get_db)],
    jwt_handler: Annotated[JWTHandler, Depends(get_jwt_handler)],
) -> Response:
    """Authenticate user and return tokens.

    Uses OAuth2PasswordRequestForm per the OAuth2 RFC 6749 password grant
    specification, which expects form-encoded credentials rather than JSON.

    Args:
        request: FastAPI request object
        form_data: OAuth2 form data containing username and password
        db: Database session
        jwt_handler: JWT handler instance

    Returns:
        Response with access and refresh tokens and cookies

    Raises:
        HTTPException: If credentials are invalid

    """
    ip_address = request.client.host if request.client else None
    user_agent = request.headers.get("user-agent")

    try:
        outcome = await verify_login(
            db,
            form_data.username,
            form_data.password,
            ip_address=ip_address,
            user_agent=user_agent,
        )
    except LoginBlockedError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(exc),
        ) from exc

    user = outcome.user
    if user is None:
        if outcome.reason == REASON_ACCOUNT_DISABLED:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=outcome.error or "Login failed")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=outcome.error or "Login failed",
            headers={"WWW-Authenticate": "Bearer"},
        )

    access_token = jwt_handler.create_access_token(str(user.id))
    refresh_jti = uuid.uuid4().hex
    refresh_token = jwt_handler.create_refresh_token(str(user.id), extra_claims={"jti": refresh_jti})
    await RefreshTokenRepository(db).set_current(user.id, refresh_jti)

    settings = get_settings()
    response = Response(
        content=TokenResponse(
            access_token=access_token,
            refresh_token=refresh_token,
            token_type="bearer",
            expires_in=settings.access_token_expire_minutes * 60,
        ).model_dump_json(),
        media_type="application/json",
    )

    response.set_cookie(
        key="access_token_cookie",
        value=access_token,
        httponly=True,
        secure=settings.use_https,
        samesite="lax",
        max_age=settings.access_token_expire_minutes * 60,
        path="/",
    )
    response.set_cookie(
        key="refresh_token_cookie",
        value=refresh_token,
        httponly=True,
        secure=settings.use_https,
        samesite="strict",
        max_age=settings.refresh_token_expire_days * 24 * 60 * 60,
        path="/",
    )

    return response


@router.post("/refresh")
@limiter.limit(REFRESH_LIMIT)  # pyright: ignore[reportUnknownMemberType, reportUntypedFunctionDecorator]
async def refresh_token(
    request: Request,
    token_request: RefreshTokenRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    jwt_handler: Annotated[JWTHandler, Depends(get_jwt_handler)],
) -> Response:
    """Refresh access token using refresh token.

    Args:
        request: FastAPI request object
        token_request: Refresh token request
        db: Database session
        jwt_handler: JWT handler instance

    Returns:
        New access and refresh tokens

    Raises:
        HTTPException: If refresh token is invalid

    """
    ip_address = request.client.host if request.client else None
    try:
        payload = jwt_handler.verify_refresh_token(token_request.refresh_token)
        user_id = payload.get("sub")
        if user_id is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token")
        user_id = int(user_id)
    except (ValueError, TypeError, DecodeError, InvalidTokenError):
        log_suspicious_activity(
            user_id=None,
            activity_type="invalid_refresh_token",
            details={"error": "Token verification failed"},
            ip_address=ip_address,
        )
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token")

    user_repo = UserRepository(db)
    user = await user_repo.get_by_id(user_id)

    if not user or not user.is_active:
        log_suspicious_activity(
            user_id=user_id,
            activity_type="refresh_token_inactive_user",
            details={"reason": "User not found or inactive"},
            ip_address=ip_address,
        )
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found or inactive")

    refresh_repo = RefreshTokenRepository(db)
    presented_jti = payload.get("jti")
    if not isinstance(presented_jti, str) or not await refresh_repo.is_valid(user.id, presented_jti):
        # Unknown or revoked token: revoke any stored token for this user so
        # the presented token cannot be replayed, then reject the refresh.
        await refresh_repo.revoke(user.id)
        log_suspicious_activity(
            user_id=user.id,
            activity_type="refresh_token_revoked",
            details={"reason": "Presented refresh token is not the user's current token"},
            ip_address=ip_address,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token has been revoked",
        )

    new_access_token = jwt_handler.create_access_token(str(user.id))
    new_refresh_jti = uuid.uuid4().hex
    new_refresh_token = jwt_handler.create_refresh_token(str(user.id), extra_claims={"jti": new_refresh_jti})
    await refresh_repo.set_current(user.id, new_refresh_jti)

    log_token_refresh(user_id=user.id, token_type="access_and_refresh", ip_address=ip_address)

    settings = get_settings()
    response = Response(
        content=TokenResponse(
            access_token=new_access_token,
            refresh_token=new_refresh_token,
            token_type="bearer",
        ).model_dump_json(),
        media_type="application/json",
    )

    response.set_cookie(
        key="access_token_cookie",
        value=new_access_token,
        httponly=True,
        secure=settings.use_https,
        samesite="lax",
        max_age=settings.access_token_expire_minutes * 60,
        path="/",
    )
    response.set_cookie(
        key="refresh_token_cookie",
        value=new_refresh_token,
        httponly=True,
        secure=settings.use_https,
        samesite="strict",
        max_age=settings.refresh_token_expire_days * 24 * 60 * 60,
        path="/auth/refresh",
    )

    return response


@router.get("/logout")
@router.post("/logout")
async def logout(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> Response:
    """Logout user by clearing cookies and revoking the current refresh token.

    Args:
        request: FastAPI request object
        db: Database session
        current_user: Current authenticated user

    Returns:
        Redirect to home for web requests, JSON for API requests

    """
    ip_address = request.client.host if request.client else None
    log_logout(user_id=current_user.id, username=current_user.username, ip_address=ip_address)
    await RefreshTokenRepository(db).revoke(current_user.id)

    from app.api.types import ACCEPT_TYPE

    accept = request.headers.get("Accept", "")
    if ACCEPT_TYPE in accept:
        from fastapi.responses import RedirectResponse

        redirect = RedirectResponse(url="/", status_code=303)
        redirect.delete_cookie("access_token_cookie")
        redirect.delete_cookie("refresh_token_cookie")
        return redirect

    from fastapi.responses import JSONResponse

    json_response = JSONResponse(content={"message": "Logged out successfully"})
    json_response.delete_cookie("access_token_cookie")
    json_response.delete_cookie("refresh_token_cookie")
    return json_response


@router.get("/me")
async def get_current_user_info(current_user: Annotated[User, Depends(get_current_active_user)]) -> UserResponse:
    """Get current user information.

    Args:
        current_user: Current authenticated user

    Returns:
        Current user information

    """
    return UserResponse.model_validate(current_user)


@router.post("/change-password")
@limiter.limit(PASSWORD_CHANGE_LIMIT)  # pyright: ignore[reportUnknownMemberType, reportUntypedFunctionDecorator]
async def change_password(
    request: Request,
    password_data: ChangePassword,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> dict[str, str]:
    """Change user password.

    Args:
        request: FastAPI request object
        password_data: Password change data
        db: Database session
        current_user: Current authenticated user

    Returns:
        Success message

    Raises:
        HTTPException: If current password is incorrect

    """
    ip_address = request.client.host if request.client else None
    user_repo = UserRepository(db)

    if not user_repo.password_hasher.verify_password(password_data.current_password, current_user.hashed_password):
        log_suspicious_activity(
            user_id=current_user.id,
            activity_type="password_change_failed",
            details={"reason": "Current password incorrect"},
            ip_address=ip_address,
        )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Current password is incorrect")

    await user_repo.change_password(current_user.id, password_data.new_password)
    await RefreshTokenRepository(db).revoke(current_user.id)

    log_password_change(user_id=current_user.id, username=current_user.username, ip_address=ip_address)

    return {"message": "Password changed successfully"}


@router.post("/update-profile")
async def update_profile(
    update_data: UserUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> UserResponse:
    """Update user profile.

    Args:
        update_data: Profile update data
        db: Database session
        current_user: Current authenticated user

    Returns:
        Updated user information

    """
    user_repo = UserRepository(db)
    user = await user_repo.update_user(current_user.id, full_name=update_data.full_name, email=update_data.email)

    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    return UserResponse.model_validate(user)


@router.get("/api-keys")
async def list_api_keys(
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> list[APIKeyResponse]:
    """List all API keys for current user.

    Args:
        current_user: Current authenticated user
        db: Database session

    Returns:
        List of API keys

    """
    api_key_repo = APIKeyRepository(db)
    keys = await api_key_repo.get_user_api_keys(current_user.id)

    return [APIKeyResponse.model_validate(key) for key in keys]


@router.post("/api-keys", status_code=status.HTTP_201_CREATED)
async def create_api_key(
    request: Request,
    key_data: APIKeyCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> APIKeyWithSecret:
    """Create a new API key.

    Args:
        request: FastAPI request object
        key_data: API key creation data
        db: Database session
        current_user: Current authenticated user

    Returns:
        Created API key with secret (only shown once)

    """
    api_key_repo = APIKeyRepository(db)
    api_key_record, secret = await api_key_repo.create_api_key(
        user_id=current_user.id,
        name=key_data.name,
        permissions=key_data.permissions,
        expires_days=key_data.expires_days,
    )

    ip_address = request.client.host if request.client else None
    log_api_key_created(
        user_id=current_user.id,
        key_id=api_key_record.id,
        key_prefix=api_key_record.key_prefix,
        name=key_data.name,
        ip_address=ip_address,
    )

    return APIKeyWithSecret(**APIKeyResponse.model_validate(api_key_record).model_dump(), secret=secret)


@router.delete("/api-keys/{key_id}")
async def delete_api_key(
    request: Request,
    key_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> dict[str, str]:
    """Delete an API key.

    Args:
        request: FastAPI request object
        key_id: API key ID
        db: Database session
        current_user: Current authenticated user

    Returns:
        Success message

    Raises:
        HTTPException: If API key not found or doesn't belong to user

    """
    api_key_repo = APIKeyRepository(db)
    api_key_record = await api_key_repo.get_by_id(key_id)

    if not api_key_record:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="API key not found")

    if api_key_record.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized to delete this API key")

    await api_key_repo.delete_api_key(key_id)

    ip_address = request.client.host if request.client else None
    log_api_key_deleted(user_id=current_user.id, key_id=key_id, name=api_key_record.name, ip_address=ip_address)

    return {"message": "API key deleted successfully"}
