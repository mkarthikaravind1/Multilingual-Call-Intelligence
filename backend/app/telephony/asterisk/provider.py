import json
from collections.abc import Mapping
from typing import Any

from app.core.config import Settings, get_settings
from app.telephony.asterisk.signature import MAX_AGE_SECONDS, NONCE_HEADER
from app.telephony.asterisk.signature import validate_signature as _validate_bridge_signature
from app.telephony.plivo.provider import parse_plivo_media_stream_event
from app.telephony.provider import (
    CallProviderStatus,
    CallStatusEvent,
    DialAnswerEvent,
    DialPlan,
    InboundCallEvent,
    MediaStreamEvent,
    TelephonyProvider,
    TelephonyResponse,
    TelephonyWebhookError,
)

_UNSET = {"", "not_configured"}
_PLACEHOLDER_PREFIX = "replace-with-"

_STATUS_MAP: dict[str, CallProviderStatus] = {
    "ringing": CallProviderStatus.RINGING,
    "in-progress": CallProviderStatus.IN_PROGRESS,
    "completed": CallProviderStatus.COMPLETED,
    "failed": CallProviderStatus.FAILED,
    "busy": CallProviderStatus.BUSY,
    "no-answer": CallProviderStatus.NO_ANSWER,
    "cancel": CallProviderStatus.CANCELLED,
    "timeout": CallProviderStatus.TIMEOUT,
}


class AsteriskConfigurationError(Exception):
    pass


class AsteriskTelephonyProvider(TelephonyProvider):
    """Calls handled by an Asterisk server. The bridge service
    (telephony-bridge/) controls Asterisk and speaks to this backend: form
    posts for the call's events, and on the media stream the same frames
    Plivo sends."""

    name = "asterisk"

    def __init__(self, settings: Settings | None = None) -> None:
        settings = settings or get_settings()
        secret = settings.asterisk_bridge_secret.strip()
        if secret in _UNSET or secret.startswith(_PLACEHOLDER_PREFIX):
            raise AsteriskConfigurationError("ASTERISK_BRIDGE_SECRET is not configured.")
        self._secret = secret
        self._dial_targets = tuple(
            target.strip()
            for target in settings.asterisk_icr_dial_targets.split(",")
            if target.strip()
        )
        self._caller_id = settings.asterisk_icr_caller_id.strip()
        self._dial_timeout = settings.asterisk_icr_dial_timeout_seconds

    def validate_signature(
        self, headers: Mapping[str, str], url: str, params: Mapping[str, str]
    ) -> bool:
        return _validate_bridge_signature(self._secret, headers, url, params)

    # A request's timestamp is accepted MAX_AGE_SECONDS either side of now.
    replay_window_seconds = 2.0 * MAX_AGE_SECONDS

    def replay_key(self, headers: Mapping[str, str]) -> str | None:
        """The bridge's nonce, new on every request (a retry included), so a
        copy of a signed request is refused (see _check_webhook)."""
        return headers.get(NONCE_HEADER) or None

    def parse_inbound_call(self, params: Mapping[str, str]) -> InboundCallEvent:
        return InboundCallEvent(
            provider_call_id=_call_id(params),
            from_number=params.get("From", ""),
            to_number=params.get("To", ""),
        )

    def parse_call_status(self, params: Mapping[str, str]) -> CallStatusEvent:
        status = _STATUS_MAP.get(
            (params.get("CallStatus") or "").strip().lower(), CallProviderStatus.UNKNOWN
        )
        duration_seconds = None
        raw_duration = params.get("Duration")
        if raw_duration is not None:
            try:
                duration_seconds = float(raw_duration)
            except ValueError:
                duration_seconds = None
        return CallStatusEvent(
            provider_call_id=_call_id(params), status=status, duration_seconds=duration_seconds
        )

    def parse_dial_answer(self, params: Mapping[str, str]) -> DialAnswerEvent | None:
        target = (params.get("AnsweredTarget") or "").strip()
        if not target:
            raise TelephonyWebhookError("Bridge dial callback does not say who answered.")
        return DialAnswerEvent(provider_call_id=_call_id(params), answered_target=target)

    def build_stream_response(
        self, stream_url: str, dial: DialPlan | None = None
    ) -> TelephonyResponse:
        dial = dial or DialPlan()
        return TelephonyResponse(
            content=json.dumps(
                {
                    "stream_url": stream_url,
                    "targets": list(dial.targets or self._dial_targets),
                    "caller_id": dial.caller_id or self._caller_id or None,
                    "dial_timeout_seconds": self._dial_timeout,
                }
            ),
            content_type="application/json",
        )

    def parse_media_stream_event(
        self, raw_event: Mapping[str, Any], encoding: str | None = None
    ) -> MediaStreamEvent:
        return parse_plivo_media_stream_event(raw_event, encoding)


def _call_id(params: Mapping[str, str]) -> str:
    call_id = (params.get("CallId") or "").strip()
    if not call_id:
        raise TelephonyWebhookError("Bridge request is missing CallId.")
    return call_id
