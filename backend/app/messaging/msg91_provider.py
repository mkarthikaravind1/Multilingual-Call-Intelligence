"""Customer summary delivery through MSG91 (DLT-registered business SMS).

Business SMS in India must match a template approved on DLT, so this
provider never sends free text: it sends the MSG91 template id for the
fitted DLT template (app.messaging.dlt_templates) and the slot values.
The DLT entity id, sender header and DLT template id are linked to each
MSG91 template in the MSG91 panel; the MSG91 template must name its slots
##var1##, ##var2##, ##var3## in order.

Request (MSG91 Flow API, v5):
    POST https://control.msg91.com/api/v5/flow
    header authkey: <key>
    {"template_id": "...", "short_url": "0",
     "recipients": [{"mobiles": "91XXXXXXXXXX", "var1": "...", ...}]}
Reply: {"type": "success", "message": "<request id>"} or
       {"type": "error", "message": "<why>"} (sometimes with HTTP 200).

MSG91 takes no message id from the caller, so a repeated request is a
second SMS. A request is repeated only when it clearly never reached MSG91
(the connection failed) or MSG91 refused it for load (429). When the
outcome is unknown (a timeout after sending, a 5xx), the SMS is taken as
sent: a missing summary is better than texting the customer twice.
"""

import logging
import time
from collections.abc import Callable

import httpx

from app.domain.customer_contact import CustomerContact, MessagingChannel
from app.messaging.dlt_templates import DltTemplate, FittedSms
from app.services.customer_summary_delivery_service import CustomerSummaryDeliveryProvider

logger = logging.getLogger(__name__)

FLOW_URL = "https://control.msg91.com/api/v5/flow"
# Recorded as the provider message id when MSG91 may have sent the SMS
# but did not say so.
OUTCOME_UNKNOWN_ID = "msg91-outcome-unknown"

_MAX_ERROR_DETAIL = 300
# The request never left this machine, so trying again cannot send twice.
_NOT_SENT_ERRORS = (httpx.ConnectError, httpx.ConnectTimeout)
_UNKNOWN_OUTCOME_ERRORS = (httpx.TimeoutException, httpx.RemoteProtocolError, httpx.ReadError)


class Msg91Error(Exception):
    pass


def indian_mobile(phone_number: str) -> str:
    """phone_number as MSG91 wants it: 91 and the 10-digit mobile number."""
    digits = "".join(char for char in phone_number if char.isdigit())
    if len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) == 10:
        digits = "91" + digits
    if len(digits) != 12 or not digits.startswith("91") or digits[2] not in "6789":
        raise Msg91Error("The customer's phone number is not an Indian mobile number.")
    return digits


class Msg91DeliveryProvider(CustomerSummaryDeliveryProvider):
    supported_channels = frozenset({MessagingChannel.SMS})

    def __init__(
        self,
        auth_key: str,
        template_ids: dict[DltTemplate, str],
        url: str = FLOW_URL,
        timeout_seconds: float = 10.0,
        retry_attempts: int = 0,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
        retry_backoff_seconds: float = 1.0,
    ) -> None:
        if not auth_key.strip():
            raise ValueError("MSG91 auth key must not be empty.")
        missing = [t.value for t in DltTemplate if not template_ids.get(t, "").strip()]
        if missing:
            raise ValueError(f"MSG91 template ids are missing for: {', '.join(missing)}.")
        if not url.strip():
            raise ValueError("MSG91 URL must not be empty.")
        if retry_attempts < 0:
            raise ValueError("retry_attempts must not be negative.")
        self._auth_key = auth_key.strip()
        self._template_ids = {t: template_ids[t].strip() for t in DltTemplate}
        self._url = url.strip()
        self._retry_attempts = retry_attempts
        self._client = client or httpx.Client(timeout=timeout_seconds)
        self._sleep = sleep
        self._retry_backoff_seconds = retry_backoff_seconds

    def send_summary(
        self,
        contact: CustomerContact,
        message: str,
        channel: MessagingChannel,
    ) -> str:
        raise Msg91Error("MSG91 sends only DLT templates; free text cannot be sent.")

    def send_summary_once(
        self,
        contact: CustomerContact,
        message: str,
        channel: MessagingChannel,
        delivery_key: str,
        template: FittedSms | None = None,
    ) -> str:
        if channel is not MessagingChannel.SMS:
            raise Msg91Error(f"MSG91 cannot send {channel.value} messages.")
        if template is None:
            raise Msg91Error("MSG91 sends only DLT templates, and none was fitted.")

        recipient = {"mobiles": indian_mobile(contact.normalized_phone_number)}
        for position, value in enumerate(template.variables, start=1):
            recipient[f"var{position}"] = value
        payload = {
            "template_id": self._template_ids[template.template],
            "short_url": "0",
            "recipients": [recipient],
        }
        headers = {"authkey": self._auth_key, "accept": "application/json"}

        attempt = 0
        while True:
            try:
                response = self._client.post(self._url, json=payload, headers=headers)
            except _NOT_SENT_ERRORS as exc:
                if attempt < self._retry_attempts:
                    attempt = self._back_off(attempt, f"connection failed: {type(exc).__name__}")
                    continue
                raise Msg91Error(f"MSG91 unreachable: {type(exc).__name__}") from exc
            except _UNKNOWN_OUTCOME_ERRORS as exc:
                return self._outcome_unknown(delivery_key, type(exc).__name__)
            except httpx.HTTPError as exc:
                raise Msg91Error(f"MSG91 request failed: {type(exc).__name__}") from exc

            if response.status_code == 429 and attempt < self._retry_attempts:
                attempt = self._back_off(attempt, "HTTP 429")
                continue
            if response.status_code >= 500:
                return self._outcome_unknown(delivery_key, f"HTTP {response.status_code}")
            return self._request_id(response)

    def _back_off(self, attempt: int, reason: str) -> int:
        delay = self._retry_backoff_seconds * (2**attempt)
        logger.warning("MSG91 %s; retrying in %.1fs", reason, delay)
        self._sleep(delay)
        return attempt + 1

    @staticmethod
    def _outcome_unknown(delivery_key: str, reason: str) -> str:
        logger.warning(
            "MSG91 may or may not have sent %s (%s); recorded as sent, not tried again",
            delivery_key,
            reason,
        )
        return OUTCOME_UNKNOWN_ID

    @staticmethod
    def _request_id(response: httpx.Response) -> str:
        if response.status_code == 401:
            raise Msg91Error("MSG91 rejected the auth key (HTTP 401).")
        try:
            body = response.json()
        except ValueError:
            body = None
        if not response.is_success:
            detail = response.text.strip()[:_MAX_ERROR_DETAIL]
            raise Msg91Error(f"MSG91 returned HTTP {response.status_code}: {detail}")
        if not isinstance(body, dict) or body.get("type") != "success":
            detail = (body.get("message") if isinstance(body, dict) else None) or response.text
            raise Msg91Error(f"MSG91 refused the SMS: {str(detail).strip()[:_MAX_ERROR_DETAIL]}")
        request_id = body.get("message")
        if not isinstance(request_id, str) or not request_id.strip():
            raise Msg91Error("MSG91 accepted the SMS but gave no request id.")
        return request_id.strip()
