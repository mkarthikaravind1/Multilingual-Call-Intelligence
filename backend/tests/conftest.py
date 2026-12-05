"""Shared test setup.

Tests never read the repository's .env: it holds local secrets and points at
real services (Redis, Postgres, Groq, Sarvam). Set before any app module is
imported, because app.core.config reads its settings at import time. Tests
that need a setting pass it explicitly (Settings(_env_file=None, ...)).
"""

import os

os.environ["APP_ENV_FILE"] = ""
# Most tests check the analysis a typed line gets in its own answer, so typed
# lines are analysed at once here; tests of the background path turn it on.
os.environ["HAND_LINES_ANALYSED_IN_BACKGROUND"] = "false"
