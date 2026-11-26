"""Threads for work that waits on the speech recogniser or the AI.

Starlette runs the API's ordinary (non-async) endpoints on a shared pool of
40 threads. When live calls send audio for transcription and post-call AI
work on that same pool, a slow provider fills it and every page waits: in
the audit's load test, 50 calls with a 3 s recogniser made the supervisor's
Ongoing Calls page take 13 s. Such work runs here instead, on its own
threads (PROVIDER_WORKERS), and pages keep theirs."""

import asyncio
import contextvars
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any, TypeVar

from app.core.config import get_settings

T = TypeVar("T")

_executor: ThreadPoolExecutor | None = None
_guard = threading.Lock()


def _pool() -> ThreadPoolExecutor:
    global _executor
    with _guard:
        if _executor is None:
            _executor = ThreadPoolExecutor(
                max_workers=max(1, get_settings().provider_workers),
                thread_name_prefix="provider",
            )
        return _executor


async def run_on_provider_pool(function: Callable[..., T], *args: Any) -> T:
    """Run function(*args) on the provider threads and wait for it. The
    caller's context (the request id in log lines) goes with it."""
    context = contextvars.copy_context()
    return await asyncio.get_running_loop().run_in_executor(
        _pool(), context.run, function, *args
    )
