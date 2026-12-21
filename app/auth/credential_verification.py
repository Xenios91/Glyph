"""Shared credential verification for the API and web login paths.

Both ``POST /auth/token`` and the web form ``POST /login`` must apply the
same brute-force lockout and security logging. This helper centralises that
logic so the two paths cannot drift apart.
"""

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.security_logger import (
    is_blocked,
    log_login_attempt,
    log_login_failure,
    log_login_success,
    log_suspicious_activity,
)
from app.database.models import User
from app.database.repository import UserRepository

REASON_INVALID_CREDENTIALS = "invalid_credentials"
REASON_ACCOUNT_DISABLED = "account_disabled"


class LoginBlockedError(Exception):
    """Raised when the caller is currently blocked due to excessive failures."""

    def __init__(self) -> None:
        super().__init__("Too many failed login attempts. Please try again later.")


@dataclass
class LoginOutcome:
    """Result of a credential verification.

    Attributes:
        user: The authenticated user, or None if the login failed.
        error: Human-readable error message when ``user`` is None.
        reason: Machine-readable failure reason when ``user`` is None
            (``REASON_INVALID_CREDENTIALS`` or ``REASON_ACCOUNT_DISABLED``).

    """

    user: User | None
    error: str | None = None
    reason: str | None = None


async def verify_login(
    db: AsyncSession,
    username: str,
    password: str,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> LoginOutcome:
    """Verify credentials with brute-force lockout and security logging.

    Applies the shared failure-based lockout, records the attempt, and logs
    the outcome (success or failure) so the API and web login paths are
    protected identically.

    Args:
        db: Database session.
        username: The username.
        password: The password.
        ip_address: Optional client IP address.
        user_agent: Optional user agent string.

    Returns:
        A LoginOutcome with the user on success, or an error message and
        reason on failure.

    Raises:
        LoginBlockedError: If the username or IP is currently blocked due
            to excessive failures.

    """
    if is_blocked(username, ip_address):
        log_suspicious_activity(
            user_id=None,
            activity_type="login_blocked",
            details={"username": username, "reason": "Excessive failures"},
            ip_address=ip_address,
        )
        raise LoginBlockedError()

    log_login_attempt(username=username, ip_address=ip_address, user_agent=user_agent)

    user = await UserRepository(db).verify_credentials(username, password)

    if user is None:
        log_login_failure(username=username, reason="Invalid credentials", ip_address=ip_address)
        return LoginOutcome(user=None, error="Incorrect username or password", reason=REASON_INVALID_CREDENTIALS)

    if not user.is_active:
        log_login_failure(username=username, reason="Account disabled", ip_address=ip_address)
        return LoginOutcome(user=None, error="User account is disabled", reason=REASON_ACCOUNT_DISABLED)

    log_login_success(user_id=user.id, username=user.username, ip_address=ip_address)
    return LoginOutcome(user=user)
