"""The bridge's requests to the Call Intelligence backend."""

import asyncio
import hashlib
import hmac
import logging
import secrets
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from urllib.parse import urlencode, urlsplit

import aiohttp

logger = logging.getLogger(__name__)

SIGNATURE_HEADER = "X-Bridge-Signature"
TIMESTAMP_HEADER = "X-Bridge-Timestamp"
# A new random value on every request the bridge sends (retries included),
# signed with it: the backend refuses one it has seen, so a captured request
# cannot be sent again while its timestamp is still accepted.
NONCE_HEADER = "X-Bridge-Nonce"

_WEBHOOK_PATH = "/api/v1/telephony/asterisk"
# A caller is waiting: the backend gets little time before the fallback.
_ANSWER_ATTEMPTS = 2
_ANSWER_TIMEOUT_SECONDS = 3.0
_REPORT_TIMEOUT_SECONDS = 10.0
_DIAL_ATTEMPTS = 3
# About a minute of retries; after that the backend's stale-call sweep ends
# the call.
_STATUS_ATTEMPTS = 7
_RETRY_BASE_SECONDS = 0.5


def compute_signature(
    secret: str, timestamp: str, path: str, params: Mapping[str, str]
) -> str:
    """How the backend signs its commands to the bridge. The formula is in
    backend/app/telephony/asterisk/signature.py as well."""
    message = f"{timestamp}.{path}.{urlencode(sorted(params.items()))}"
    return hmac.new(secret.encode(), message.encode(), hashlib.sha256).hexdigest()


def compute_request_signature(
    secret: str, timestamp: str, nonce: str, path: str, params: Mapping[str, str]
) -> str:
    """How the bridge signs its requests to the backend: as commands are,
    with the request's nonce after the timestamp. The formula is in
    backend/app/telephony/asterisk/signature.py as well."""
    message = f"{timestamp}.{nonce}.{path}.{urlencode(sorted(params.items()))}"
    return hmac.new(secret.encode(), message.encode(), hashlib.sha256).hexdigest()


@dataclass(frozen=True)
class CallPlan:
    """What the backend wants done with a call."""

    # None: the backend could not be asked, so the audio goes nowhere.
    stream_url: str | None
    targets: tuple[str, ...]
    caller_id: str | None
    dial_timeout_seconds: int


class BackendClient:
    def __init__(
        self,
        http: aiohttp.ClientSession,
        base_url: str,
        secret: str,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.time,
        nonce: Callable[[], str] = lambda: secrets.token_hex(16),
    ) -> None:
        self._http = http
        self._base_url = base_url.rstrip("/")
        self._secret = secret
        self._sleep = sleep
        self._clock = clock
        self._nonce = nonce

    async def answer(self, call_id: str, from_address: str, to_number: str) -> CallPlan | None:
        """Who to ring for this call. Asking again for the same call is safe
        and gives a new stream address. None: the backend did not say."""
        body = await self._post(
            "answer",
            {"CallId": call_id, "From": from_address, "To": to_number},
            attempts=_ANSWER_ATTEMPTS,
            timeout=_ANSWER_TIMEOUT_SECONDS,
        )
        if body is None:
            return None
        try:
            return CallPlan(
                stream_url=str(body["stream_url"]),
                targets=tuple(str(target) for target in body["targets"]),
                caller_id=body.get("caller_id"),
                dial_timeout_seconds=int(body["dial_timeout_seconds"]),
            )
        except (KeyError, TypeError, ValueError):
            logger.error("The backend's answer for call %s could not be read", call_id)
            return None

    async def dial_answered(self, call_id: str, target: str) -> bool:
        body = await self._post(
            "dial",
            {"CallId": call_id, "AnsweredTarget": target},
            attempts=_DIAL_ATTEMPTS,
            timeout=_REPORT_TIMEOUT_SECONDS,
        )
        return body is not None

    async def status(self, call_id: str, status: str, duration_seconds: float) -> bool:
        body = await self._post(
            "status",
            {
                "CallId": call_id,
                "CallStatus": status,
                "Duration": f"{max(duration_seconds, 0.0):.3f}",
            },
            attempts=_STATUS_ATTEMPTS,
            timeout=_REPORT_TIMEOUT_SECONDS,
        )
        return body is not None

    async def _post(
        self, webhook: str, params: dict[str, str], *, attempts: int, timeout: float
    ) -> dict | None:
        """The response's JSON ({} if it has none); None if it never succeeded."""
        url = f"{self._base_url}{_WEBHOOK_PATH}/{webhook}"
        for attempt in range(attempts):
            if attempt:
                await self._sleep(_RETRY_BASE_SECONDS * 2 ** (attempt - 1))
            timestamp = str(int(self._clock()))
            # A new one for each attempt: the backend may have seen the last.
            nonce = self._nonce()
            headers = {
                TIMESTAMP_HEADER: timestamp,
                NONCE_HEADER: nonce,
                SIGNATURE_HEADER: compute_request_signature(
                    self._secret, timestamp, nonce, urlsplit(url).path, params
                ),
            }
            try:
                async with self._http.post(
                    url,
                    data=params,
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=timeout),
                ) as response:
                    if response.status < 300:
                        if response.content_type == "application/json":
                            return await response.json()
                        return {}
                    if response.status < 500 and response.status != 429:
                        logger.error(
                            "The backend refused %s for call %s: HTTP %d",
                            webhook,
                            params["CallId"],
                            response.status,
                        )
                        return None
                    logger.warning(
                        "The backend answered %s with HTTP %d", webhook, response.status
                    )
            except (aiohttp.ClientError, TimeoutError) as exc:
                logger.warning("Could not reach the backend for %s: %r", webhook, exc)
        logger.error("Gave up sending %s for call %s", webhook, params["CallId"])
        return None
