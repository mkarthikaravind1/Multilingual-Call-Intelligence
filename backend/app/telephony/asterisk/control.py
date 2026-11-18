"""The backend's commands to the bridge service (telephony-bridge/): place a
call, hang up, hold. Signed the same way as the bridge's requests to us."""

import logging
import time
from urllib.parse import urlsplit

import httpx

from app.telephony.asterisk.signature import (
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    compute_signature,
)

logger = logging.getLogger(__name__)

_TIMEOUT_SECONDS = 5.0
BRIDGE_UNAVAILABLE = "bridge_unavailable"


class CallControlError(Exception):
    """A command did not go through; code says why."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class BridgeCallControl:
    def __init__(
        self,
        base_url: str,
        secret: str,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._secret = secret
        self._transport = transport

    def place_call(
        self, call_id: str, from_address: str, to_number: str, timeout_seconds: int
    ) -> None:
        """Ring the executive, then the customer."""
        response = self._send(
            "calls",
            {
                "CallId": call_id,
                "From": from_address,
                "To": to_number,
                "DialTimeout": str(timeout_seconds),
            },
        )
        if response.status_code >= 300:
            raise CallControlError(_error_code(response))

    def hang_up(self, call_id: str) -> None:
        response = self._send("hangup", {"CallId": call_id})
        # 404: the call has already ended.
        if response.status_code >= 300 and response.status_code != 404:
            raise CallControlError(_error_code(response))

    def set_hold(self, call_id: str, on_hold: bool, customer_is_caller: bool) -> None:
        response = self._send(
            "hold",
            {
                "CallId": call_id,
                "OnHold": "true" if on_hold else "false",
                "CustomerIsCaller": "true" if customer_is_caller else "false",
            },
        )
        if response.status_code >= 300:
            raise CallControlError(_error_code(response))

    def _send(self, command: str, form: dict[str, str]) -> httpx.Response:
        url = f"{self._base_url}/control/{command}"
        timestamp = str(int(time.time()))
        headers = {
            TIMESTAMP_HEADER: timestamp,
            SIGNATURE_HEADER: compute_signature(
                self._secret, timestamp, urlsplit(url).path, form
            ),
        }
        try:
            with httpx.Client(timeout=_TIMEOUT_SECONDS, transport=self._transport) as client:
                return client.post(url, data=form, headers=headers)
        except httpx.HTTPError as exc:
            logger.warning("The telephony bridge could not be reached: %r", exc)
            raise CallControlError(BRIDGE_UNAVAILABLE) from exc


def _error_code(response: httpx.Response) -> str:
    try:
        return str(response.json()["error"])
    except (ValueError, KeyError, TypeError):
        return BRIDGE_UNAVAILABLE
