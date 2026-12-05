"""Passwords are hashed with bcrypt directly (passlib is gone); every hash
stored before still signs its user in."""

import pytest

from app.security.password import MAX_PASSWORD_BYTES, hash_password, verify_password


def test_a_hash_checks_its_own_password_only():
    stored = hash_password("correct horse battery")
    assert stored.startswith("$2b$12$")
    assert verify_password("correct horse battery", stored)
    assert not verify_password("correct horse batterY", stored)


@pytest.mark.parametrize("password", ["வணக்கம் சார் 123", "ఆరోగ్యం!", "x" * MAX_PASSWORD_BYTES])
def test_unicode_and_the_longest_passwords_work(password):
    assert verify_password(password, hash_password(password))


@pytest.mark.parametrize("stored", ["", "not-a-hash", "$2b$12$short", "plain text é"])
def test_something_that_is_not_a_bcrypt_hash_matches_nothing(stored):
    assert not verify_password("anything", stored)


def test_empty_and_too_long_passwords_are_refused():
    with pytest.raises(ValueError):
        hash_password("")
    with pytest.raises(ValueError):
        hash_password("x" * (MAX_PASSWORD_BYTES + 1))
    assert not verify_password("", hash_password("something"))


def test_hashes_made_by_passlib_still_sign_in_and_the_other_way_round():
    context = pytest.importorskip("passlib.context").CryptContext(schemes=["bcrypt"])
    old = context.hash("an older password")
    assert verify_password("an older password", old)
    assert not verify_password("another password", old)
    assert context.verify("a newer password", hash_password("a newer password"))


@pytest.mark.parametrize("prefix", ["$2a$", "$2y$"])
def test_other_bcrypt_spellings_are_read(prefix):
    stored = hash_password("same password")
    assert verify_password("same password", prefix + stored[4:])
