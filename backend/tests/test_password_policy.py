"""Which new passwords an admin may set (app.security.password_policy)."""

import pytest

from app.domain.user import UserRole
from app.security.password_policy import MIN_PASSWORD_LENGTH, password_problem
from app.services.user_management_service import UserManagementError, UserManagementService
from app.domain.user_repository import InMemoryUserRepository
from app.services.auth_service import AuthService


@pytest.mark.parametrize(
    "password",
    [
        "Brake-pad-for-Priya",
        "kaveri river 2026",
        "தமிழ் கடவுச்சொல் 9",  # Tamil words
        "correct horse battery staple",
    ],
)
def test_good_passwords_are_accepted(password):
    assert password_problem(password, "priya.s@dealer.com") is None


@pytest.mark.parametrize(
    "password, reason",
    [
        ("short-1", "at least 10"),
        ("Password@123", "commonly used"),
        ("password1234", "commonly used"),
        ("Welcome2026!", "commonly used"),
        ("chennai12345", "commonly used"),
        ("qwertyuiop", "commonly used"),
        ("aaaaaaaaaaaa", "one or two different"),
        ("abababababab", "one or two different"),
        ("1234567890", "neighbouring keys"),
        ("0987654321", "neighbouring keys"),
        ("ghijklmnopq", "neighbouring keys"),
        ("asdfghjklzx", "neighbouring keys"),
        ("Priya.s-2026!", "email name"),
    ],
)
def test_weak_passwords_are_refused_with_a_reason(password, reason):
    problem = password_problem(password, "priya.s@dealer.com")

    assert problem is not None and reason in problem


def test_the_minimum_is_ten():
    assert MIN_PASSWORD_LENGTH == 10
    assert password_problem("Kx7#pQ2!vL") is None
    assert "at least 10" in password_problem("Kx7#pQ2!v")


def test_admins_cannot_create_or_reset_to_a_weak_password():
    repository = InMemoryUserRepository()
    users = UserManagementService(repository, AuthService(repository))
    admin = users.create_user("admin@dealer.com", "Kaveri-gate-7781", UserRole.ADMIN)

    with pytest.raises(UserManagementError, match="commonly used"):
        users.create_user("new@dealer.com", "Password@123", UserRole.ICR)
    with pytest.raises(UserManagementError, match="email name"):
        users.reset_password(admin.user_id, "admin@dealer-2026", admin)
    assert users.reset_password(admin.user_id, "River-stone-4421", admin)
