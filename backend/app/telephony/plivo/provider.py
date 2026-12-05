from xml.sax.saxutils import escape
from collections.abc import Mapping
from typing import Any

from app.core.config import Settings, get_settings
from app.telephony.plivo.audio import (
    MULAW,
    PlivoAudioDecodingError,
    decode_media_payload,
    normalize_encoding,
)
from app.telephony.plivo.signature import NONCE_HEADER as PLIVO_NONCE_HEADER
from app.telephony.plivo.signature import validate_signature as _validate_plivo_signature
from app.telephony.provider import (
    CallProviderStatus,
    CallStatusEvent,
    DialAnswerEvent,
    DialPlan,
    InboundCallEvent,
    MediaStreamEvent,
    TelephonyProvider,
    TelephonyResponse,
    TelephonyStreamError,
    TelephonyWebhookError,
)

_UNCONFIGURED = "not_configured"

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

_DEFAULT_SAMPLE_RATE = 8000
# PLIVO_STREAM_AUDIO -> the <Stream> contentType. 16 kHz linear PCM keeps
# more of the speech than 8 kHz mu-law (better transcription, notably of
# Tamil consonants); the codec is always asked for explicitly.
_STREAM_CONTENT_TYPES = {
    "mulaw_8k": "audio/x-mulaw;rate=8000",
    "l16_8k": "audio/x-l16;rate=8000",
    "l16_16k": "audio/x-l16;rate=16000",
}
_STREAM_TIMEOUT_SECONDS = 86400
_ATTRIBUTE_ENTITIES = {'"': "&quot;"}
_TRACKS = frozenset({"inbound", "outbound"})
# What the <Dial> callback reports once a rung party has picked up.
_DIAL_ANSWERED = frozenset({"answer", "connected"})


class PlivoConfigurationError(Exception):
    pass


class PlivoTelephonyProvider(TelephonyProvider):
    name = "plivo"

    def __init__(self, settings: Settings | None = None) -> None:
        settings = settings or get_settings()
        auth_token = settings.plivo_auth_token.strip()
        if not auth_token or auth_token == _UNCONFIGURED:
            raise PlivoConfigurationError("Plivo auth token is not configured.")
        self._auth_token = auth_token
        self._validate_signatures = settings.plivo_validate_signatures
        self._icr_dial_targets = tuple(
            target.strip()
            for target in settings.plivo_icr_dial_targets.split(",")
            if target.strip()
        )
        self._icr_caller_id = settings.plivo_icr_caller_id.strip()
        self._icr_dial_timeout = settings.plivo_icr_dial_timeout_seconds
        audio = settings.plivo_stream_audio.strip().lower()
        if audio not in _STREAM_CONTENT_TYPES:
            raise PlivoConfigurationError(
                f"Unsupported PLIVO_STREAM_AUDIO {settings.plivo_stream_audio!r}. "
                f"Available: {sorted(_STREAM_CONTENT_TYPES)}."
            )
        self._content_type = _STREAM_CONTENT_TYPES[audio]

    def validate_signature(
        self, headers: Mapping[str, str], url: str, params: Mapping[str, str]
    ) -> bool:
        if not self._validate_signatures:
            return True
        return _validate_plivo_signature(self._auth_token, headers, url, params)

    # A V3 signature carries no time, so a copy would stay valid for ever:
    # its nonce is remembered for a week.
    replay_window_seconds = 7 * 86400.0

    def replay_key(self, headers: Mapping[str, str]) -> str | None:
        if not self._validate_signatures:
            return None
        return headers.get(PLIVO_NONCE_HEADER) or None

    def parse_inbound_call(self, params: Mapping[str, str]) -> InboundCallEvent:
        call_uuid = params.get("CallUUID", "")
        if not call_uuid.strip():
            raise TelephonyWebhookError("Plivo answer webhook missing CallUUID.")
        return InboundCallEvent(
            provider_call_id=call_uuid,
            from_number=params.get("From", ""),
            to_number=params.get("To", ""),
        )

    def parse_call_status(self, params: Mapping[str, str]) -> CallStatusEvent:
        call_uuid = params.get("CallUUID", "")
        if not call_uuid.strip():
            raise TelephonyWebhookError("Plivo status webhook missing CallUUID.")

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
            provider_call_id=call_uuid, status=status, duration_seconds=duration_seconds
        )

    def parse_dial_answer(self, params: Mapping[str, str]) -> DialAnswerEvent | None:
        stage = (params.get("DialAction") or params.get("DialBLegStatus") or "").strip().lower()
        if stage not in _DIAL_ANSWERED:
            return None
        call_uuid = (params.get("DialALegUUID") or params.get("CallUUID") or "").strip()
        target = (params.get("DialBLegTo") or "").strip()
        if not call_uuid or not target:
            raise TelephonyWebhookError("Plivo dial callback missing the call or who answered.")
        return DialAnswerEvent(provider_call_id=call_uuid, answered_target=target)

    def build_stream_response(
        self, stream_url: str, dial: DialPlan | None = None
    ) -> TelephonyResponse:
        dial = dial or DialPlan()
        dial_targets = dial.targets or self._icr_dial_targets
        if not dial_targets:
            # No ICR to dial: stream the caller only, and hold the call open
            # for as long as the stream runs.
            stream = (
                f'<Stream bidirectional="false" keepCallAlive="true" '
                f'contentType="{self._content_type}">{escape(stream_url)}</Stream>'
            )
            return _xml_response(stream)

        # Stream both sides as separate tracks (inbound = the customer,
        # outbound = the ICR), in the background (keepCallAlive="false"), so
        # Plivo goes straight on to dial the ICR.
        stream = (
            f'<Stream bidirectional="false" keepCallAlive="false" audioTrack="both" '
            f'streamTimeout="{_STREAM_TIMEOUT_SECONDS}" '
            f'contentType="{self._content_type}">{escape(stream_url)}</Stream>'
        )
        attributes = ""
        caller_id = dial.caller_id or self._icr_caller_id
        if caller_id:
            attributes += f' callerId="{escape(caller_id, _ATTRIBUTE_ENTITIES)}"'
        if dial.callback_url:
            # Plivo reports who picked up here (see parse_dial_answer).
            attributes += (
                f' callbackUrl="{escape(dial.callback_url, _ATTRIBUTE_ENTITIES)}"'
                ' callbackMethod="POST"'
            )
        targets = "".join(_dial_target(target) for target in dial_targets)
        return _xml_response(
            f"{stream}<Dial{attributes} timeout=\"{self._icr_dial_timeout}\">{targets}</Dial>"
        )

    def parse_media_stream_event(
        self, raw_event: Mapping[str, Any], encoding: str | None = None
    ) -> MediaStreamEvent:
        return parse_plivo_media_stream_event(raw_event, encoding)

    @staticmethod
    def _parse_start(raw_event: Mapping[str, Any]) -> MediaStreamEvent:
        start = raw_event.get("start") or {}
        media_format = start.get("mediaFormat") or {}
        raw_encoding = media_format.get("encoding")
        encoding = normalize_encoding(raw_encoding)

        if encoding is None:
            raise TelephonyStreamError(
                f"Unsupported Plivo media encoding: {raw_encoding!r}. "
                "Only mu-law and L16 are supported."
            )

        try:
            sample_rate = int(media_format.get("sampleRate", _DEFAULT_SAMPLE_RATE))
        except (TypeError, ValueError):
            sample_rate = _DEFAULT_SAMPLE_RATE

        raw_tracks = start.get("tracks")
        tracks = (
            tuple(str(t).strip().lower() for t in raw_tracks if str(t).strip().lower() in _TRACKS)
            if isinstance(raw_tracks, list)
            else ()
        )
        call_uuid = str(start.get("callId") or "").strip()
        return MediaStreamEvent(
            event_type="start",
            sample_rate=sample_rate,
            tracks=tracks,
            encoding=encoding,
            provider_call_id=call_uuid or None,
        )

    @staticmethod
    def _parse_media(raw_event: Mapping[str, Any], encoding: str = MULAW) -> MediaStreamEvent:
        media = raw_event.get("media") or {}
        payload = media.get("payload")
        if not isinstance(payload, str) or not payload:
            raise TelephonyStreamError("Plivo media event is missing an audio payload.")

        raw_chunk = media.get("chunk")
        try:
            sequence = int(raw_chunk) if raw_chunk is not None else None
        except (TypeError, ValueError):
            sequence = None

        try:
            audio = decode_media_payload(payload, encoding)
        except PlivoAudioDecodingError as exc:
            raise TelephonyStreamError(str(exc)) from exc

        raw_track = media.get("track")
        track = raw_track.strip().lower() if isinstance(raw_track, str) else None
        return MediaStreamEvent(
            event_type="media",
            sequence=sequence,
            audio=audio,
            track=track if track in _TRACKS else None,
        )


def parse_plivo_media_stream_event(
    raw_event: Mapping[str, Any], encoding: str | None = None
) -> MediaStreamEvent:
    """Parse one Plivo media-stream frame. Needs no Plivo credentials, so test
    calls can stream Plivo-format audio without a Plivo account. encoding:
    the stream's, from its "start" event (default mu-law)."""
    event_type = str(raw_event.get("event", "")).strip().lower()

    if event_type == "start":
        return PlivoTelephonyProvider._parse_start(raw_event)
    if event_type == "media":
        return PlivoTelephonyProvider._parse_media(raw_event, encoding or MULAW)
    if event_type == "stop":
        return MediaStreamEvent(event_type="stop")

    raise TelephonyStreamError(f"Unknown Plivo stream event: {event_type!r}.")


def _xml_response(body: str) -> TelephonyResponse:
    xml = f'<?xml version="1.0" encoding="UTF-8"?><Response>{body}</Response>'
    return TelephonyResponse(content=xml, content_type="application/xml")


def _dial_target(target: str) -> str:
    """A phone number, or a SIP endpoint (sip:icr@example.com)."""
    if target.lower().startswith("sip:"):
        return f"<User>{escape(target)}</User>"
    return f"<Number>{escape(target)}</Number>"
