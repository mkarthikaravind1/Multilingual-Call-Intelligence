"""Signing out on the server (SEC-14, audit 2026-11-25): POST /auth/logout
raises the user's token_version, which ends every token the user holds,
refresh included. Before, signing out only cleared the browser."""

import time
from dataclasses import replace

import jwt
import pytest

from app.core.config import Settings
from app.domain.user import User, UserRole
from app.domain.user_repository import InMemoryUserRepository
from app.security.jwt import create_access_token
from app.security.password import hash_password
from app.services.audit_log import AuditFilter
from tests.test_management_role import _Api

PASSWORD = "River-stone-4421"


@pytest.fixture
def api() -> _Api:
    return _Api()


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _calls(api: _Api, headers: dict[str, str]) -> int:
    return api.client.get("/api/v1/calls", headers=headers).status_code


def test_signing_out_ends_the_token_and_its_refresh(api):
    headers = api.user("icr-1", UserRole.ICR)
    assert _calls(api, headers) == 200

    assert api.client.post("/api/v1/auth/logout", headers=headers).status_code == 204

    assert _calls(api, headers) == 401
    assert api.client.post("/api/v1/auth/refresh", headers=headers).status_code == 401
    assert api.client.post("/api/v1/auth/logout", headers=headers).status_code == 401


def test_signing_out_ends_the_users_other_sessions_too(api):
    this_browser = api.user("icr-1", UserRole.ICR)
    user = api.services.user_repository.get_by_id("icr-1")
    other_browser = _bearer(create_access_token(user))
    refreshed = api.client.post("/api/v1/auth/refresh", headers=other_browser)
    refreshed_token = _bearer(refreshed.json()["access_token"])

    api.client.post("/api/v1/auth/logout", headers=this_browser)

    assert _calls(api, other_browser) == 401
    assert _calls(api, refreshed_token) == 401


def test_other_users_stay_signed_in(api):
    one = api.user("icr-1", UserRole.ICR)
    other = api.user("icr-2", UserRole.ICR)

    api.client.post("/api/v1/auth/logout", headers=one)

    assert _calls(api, other) == 200


def test_signing_in_again_at_once_works(api):
    """A counter, not a time: a sign-in in the same second as the sign-out
    is not caught by it."""
    api.services.user_repository.save(
        User("icr-1", "icr-1@example.com", hash_password(PASSWORD), UserRole.ICR, True, time.time())
    )

    def sign_in() -> dict[str, str]:
        response = api.client.post(
            "/api/v1/auth/login", json={"email": "icr-1@example.com", "password": PASSWORD}
        )
        assert response.status_code == 200
        return _bearer(response.json()["access_token"])

    first = sign_in()
    api.client.post("/api/v1/auth/logout", headers=first)
    second = sign_in()

    assert _calls(api, first) == 401
    assert _calls(api, second) == 200


def test_a_token_from_before_the_version_counts_as_version_0(api):
    api.user("icr-1", UserRole.ICR)
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    now = int(time.time())
    old_token = jwt.encode(
        {"sub": "icr-1", "role": "ICR", "iat": now, "auth_time": now, "exp": now + 600},
        settings.auth_secret_key,
        algorithm="HS256",
    )

    assert _calls(api, _bearer(old_token)) == 200
    api.client.post("/api/v1/auth/logout", headers=_bearer(old_token))
    assert _calls(api, _bearer(old_token)) == 401


@pytest.mark.parametrize("version", ["0", 0.0, True, None])
def test_a_version_that_is_not_a_whole_number_is_refused(api, version):
    api.user("icr-1", UserRole.ICR)
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    now = int(time.time())
    token = jwt.encode(
        {"sub": "icr-1", "role": "ICR", "iat": now, "exp": now + 600, "ver": version},
        settings.auth_secret_key,
        algorithm="HS256",
    )

    assert _calls(api, _bearer(token)) == 401


@pytest.mark.parametrize(
    "role", [UserRole.ICR, UserRole.SUPERVISOR, UserRole.ADMIN, UserRole.MANAGEMENT]
)
def test_every_role_can_sign_out(api, role):
    headers = api.user("someone", role)

    assert api.client.post("/api/v1/auth/logout", headers=headers).status_code == 204


def test_signing_out_needs_a_valid_token(api):
    assert api.client.post("/api/v1/auth/logout").status_code == 401
    assert api.client.post("/api/v1/auth/logout", headers=_bearer("x.y.z")).status_code == 401


def test_a_sign_out_is_in_the_audit_log(api):
    headers = api.user("icr-1", UserRole.ICR)

    api.client.post("/api/v1/auth/logout", headers=headers)
    api.services.audit_log.flush()

    (entry,) = api.services.audit_log.search(AuditFilter(user_id="icr-1")).entries
    assert (entry.role, entry.status_code) == ("ICR", 204)
    assert "logout" in entry.action


def test_saving_an_older_copy_of_the_user_does_not_undo_a_sign_out():
    repository = InMemoryUserRepository()
    user = User("u-1", "a@dealer.com", "hash", UserRole.ICR, True, 1.0)
    repository.save(user)
    older_copy = repository.get_by_id("u-1")

    repository.end_sessions("u-1")
    repository.save(replace(older_copy, display_name="Asha"))

    stored = repository.get_by_id("u-1")
    assert (stored.token_version, stored.display_name) == (1, "Asha")


def test_ending_sessions_of_an_unknown_user_does_nothing():
    repository = InMemoryUserRepository()
    repository.end_sessions("nobody")
    assert repository.get_by_id("nobody") is None
