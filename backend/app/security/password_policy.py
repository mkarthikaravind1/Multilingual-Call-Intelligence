"""Which new passwords are refused: too short, one of the passwords people
pick most, a run of the same key or of neighbouring keys, or the user's own
email name. Checked when an admin sets a password; existing passwords keep
working. (ASVS 5.0 V6.2: length and a list of common passwords, no rules
about character classes.)"""

import re

MIN_PASSWORD_LENGTH = 10

# The most used passwords and the words at the heart of them (from public
# breach lists), plus words this business would pick. Compared in lower
# case, with any digits and symbols at the end left off: "Password@123" is
# "password".
COMMON_PASSWORDS = frozenset(
    """
    password passw0rd p@ssword p@ssw0rd passwd pass admin administrator root
    welcome welcome1 letmein login guest user test tester changeme default
    secret qwerty qwertyuiop asdfgh asdfghjkl zxcvbnm abc abcd abcdef iloveyou
    monkey dragon master shadow sunshine princess football baseball cricket
    superman batman trustno1 starwars whatever freedom hello hellohello
    computer internet india bharat chennai mumbai delhi bangalore bengaluru
    hyderabad kolkata tamil tamilnadu kerala karnataka telugu kannada
    malayalam service services motors motor garage dealer showroom workshop
    car cars vehicle bike customer support office company manager supervisor
    agent executive callcenter callcentre summer winter spring autumn
    january february march april may june july august september october
    november december monday sunday god jesus krishna ganesh murugan ram
    sairam om omsairam
    """.split()
)

_ROWS = (
    "01234567890",
    "abcdefghijklmnopqrstuvwxyz",
    "qwertyuiopasdfghjklzxcvbnm",
    "1qaz2wsx3edc4rfv5tgb6yhn7ujm8ik9ol0p",
)
_TRAILING_NOISE = re.compile(r"[\d\W_]+$")


def password_problem(password: str, email: str | None = None) -> str | None:
    """Why this password may not be set, in words for the admin; None when
    it may. (The 72-byte bcrypt limit is checked separately.)"""
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Passwords must be at least {MIN_PASSWORD_LENGTH} characters long."
    lowered = password.lower()
    core = _TRAILING_NOISE.sub("", lowered) or lowered
    if lowered in COMMON_PASSWORDS or core in COMMON_PASSWORDS:
        return "This password is one of the most commonly used ones. Choose another."
    if len(set(lowered)) <= 2:
        return "A password needs more than one or two different characters."
    if _is_run(lowered):
        return "A run of neighbouring keys is too easy to guess. Choose another."
    name = (email or "").split("@", 1)[0].strip().lower()
    if len(name) >= 4 and name in lowered:
        return "A password must not contain the user's email name."
    return None


def _is_run(text: str) -> bool:
    """The whole text is a stretch of one keyboard or alphabet row, either
    way round ("1234567890", "qwertyuiop", "zyxwvutsrq")."""
    return any(text in row or text in row[::-1] for row in _ROWS)
