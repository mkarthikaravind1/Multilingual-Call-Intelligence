import math
import time

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from app.api.audit import note_detail, note_user
from app.api.dependencies import get_auth_service, get_login_throttle, get_user_repository
from app.api.security_dependencies import get_current_session
from app.api.v1.auth_schemas import LoginRequest, TokenResponse
from app.domain.user import User
from app.domain.user_repository import UserRepository
from app.core.config import get_settings
from app.security.jwt import create_access_token
from app.services.auth_service import AuthService, InvalidCredentialsError
from app.services.login_throttle import LoginThrottle

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login", response_model=TokenResponse)
def login(
    payload: LoginRequest,
    request: Request,
    auth_service: AuthService = Depends(get_auth_service),
    throttle: LoginThrottle | None = Depends(get_login_throttle),
) -> TokenResponse:
    address = request.client.host if request.client is not None else None
    # Counted before the password is checked (see LoginThrottle).
    attempt = None if throttle is None else throttle.attempt(payload.email, address)
    if throttle is not None and attempt is None:
        minutes = math.ceil(throttle.window_seconds / 60)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many failed sign-in attempts. Try again in {minutes} minutes.",
            headers={"Retry-After": str(int(throttle.window_seconds))},
        )
    try:
        user = auth_service.authenticate(payload.email, payload.password)
    except InvalidCredentialsError:
        # The failure was counted with the attempt.
        # Who it was tried as: the only request content the audit log keeps.
        note_detail(request, email=payload.email.strip().lower()[:200])
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )
    if attempt is not None:
        attempt.succeeded()
    note_user(request, user)
    return TokenResponse(access_token=create_access_token(user))


@router.post("/refresh", response_model=TokenResponse)
def refresh(session: tuple[User, dict] = Depends(get_current_session)) -> TokenResponse:
    """A fresh access token for a signed-in user whose token has not expired
    yet. The browser calls this while a live call is in progress, so a long
    call never signs the agent out. The user is re-checked (still active, no
    password reset since) and the new token carries their current role.
    Refreshing stops AUTH_SESSION_MAX_HOURS after signing in, so a stolen
    token cannot be kept alive for ever."""
    user, claims = session
    signed_in = claims.get("auth_time", claims.get("iat"))
    max_seconds = get_settings().auth_session_max_hours * 3600
    if not isinstance(signed_in, (int, float)) or time.time() - signed_in > max_seconds:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Your session has ended. Please sign in again.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return TokenResponse(access_token=create_access_token(user, auth_time=int(signed_in)))


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    session: tuple[User, dict] = Depends(get_current_session),
    user_repository: UserRepository = Depends(get_user_repository),
) -> Response:
    """Sign out on the server: raises the user's token_version, so this
    token and every other one the user holds (another browser, a copy)
    stop working at once, refresh included. Recorded in the audit log like
    any other change."""
    user, _claims = session
    user_repository.end_sessions(user.user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
