import time

import jwt

from app.core.config import Settings, get_settings
from app.domain.user import User

_ALGORITHM = "HS256"


class TokenError(Exception):
    pass


def create_access_token(
    user: User, settings: Settings | None = None, auth_time: int | None = None
) -> str:
    """auth_time: when the user signed in (kept across refreshes, which may
    continue for AUTH_SESSION_MAX_HOURS); now for a fresh sign-in."""
    settings = settings or get_settings()
    now = int(time.time())
    payload = {
        "sub": user.user_id,
        "role": user.role.value,
        "iat": now,
        "auth_time": now if auth_time is None else auth_time,
        "exp": now + settings.auth_access_token_expire_minutes * 60,
        # The user's token_version when issued: signing out raises it, which
        # ends this token (see get_current_session).
        "ver": user.token_version,
    }
    return jwt.encode(payload, settings.auth_secret_key, algorithm=_ALGORITHM)


def decode_access_token(token: str, settings: Settings | None = None) -> dict:
    settings = settings or get_settings()
    try:
        payload = jwt.decode(
            token,
            settings.auth_secret_key,
            algorithms=[_ALGORITHM],
            # Every session token we issue has these; one without an expiry
            # would never stop working.
            options={"require": ["exp", "iat", "sub"]},
        )
    except jwt.PyJWTError as exc:
        raise TokenError("Invalid or expired token.") from exc
    # Purpose-bound tokens (stream tokens, live-call tickets) share the
    # signing key but must never authenticate as a user session.
    if "purpose" in payload:
        raise TokenError("Invalid or expired token.")
    return payload