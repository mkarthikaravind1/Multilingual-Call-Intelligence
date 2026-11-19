"""Phone calls driven from the app: placing one, and making Complete call and
Hold act on the real phone call."""

import logging
import uuid
from dataclasses import dataclass

from app.domain.conversation import CallDirection, Conversation
from app.domain.phone_number import normalize_phone_number
from app.domain.user import CALL_TAKING_ROLES, User
from app.services.call_service import CallService
from app.services.telephony_call_service import TelephonyCallService
from app.telephony.asterisk.control import BridgeCallControl, CallControlError
from app.telephony.provider import CallProviderStatus, CallStatusEvent, InboundCallEvent

logger = logging.getLogger(__name__)

_PROVIDER = "asterisk"
# The bridge names the executive's channel after the call.
_PLACED_CALL_PREFIX = "c2c-"


class PlaceCallError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class PlacingCalls:
    available: bool
    # Why not, when it is not available.
    reason: str | None = None


class PhoneCallService:
    def __init__(
        self,
        control: BridgeCallControl,
        telephony: TelephonyCallService,
        calls: CallService,
        default_country_code: str,
        dial_timeout_seconds: int,
    ) -> None:
        self._control = control
        self._telephony = telephony
        self._calls = calls
        self._default_country_code = default_country_code
        self._dial_timeout_seconds = dial_timeout_seconds

    def placing_calls(self, user: User) -> PlacingCalls:
        if user.role not in CALL_TAKING_ROLES:
            return PlacingCalls(False, "role")
        if not user.dial_target:
            return PlacingCalls(False, "no_dial_target")
        return PlacingCalls(True)

    def place_call(self, user: User, customer_number: str) -> Conversation:
        """Ring the user's phone, then the customer's. The call is on record
        from now on; the bridge reports how it goes."""
        placing = self.placing_calls(user)
        if not placing.available:
            raise PlaceCallError(placing.reason or "unavailable")
        number = normalize_phone_number(customer_number, self._default_country_code)
        if number is None:
            raise PlaceCallError("invalid_number")

        provider_call_id = f"{_PLACED_CALL_PREFIX}{uuid.uuid4().hex}"
        event = InboundCallEvent(provider_call_id, user.dial_target or "", number)
        route = self._telephony.route_call(event)
        if route.direction is not CallDirection.OUTBOUND or route.executive_user_id != user.user_id:
            # For instance the number of one of our own service centres.
            raise PlaceCallError("not_routable")
        call_id = self._telephony.start_call_from_provider(_PROVIDER, event, route)
        try:
            self._control.place_call(
                provider_call_id, user.dial_target or "", number, self._dial_timeout_seconds
            )
        except CallControlError as exc:
            self._telephony.handle_status_event(
                CallStatusEvent(provider_call_id, CallProviderStatus.FAILED)
            )
            raise PlaceCallError(exc.code) from exc
        return self._calls.get_call(call_id)

    def hang_up(self, call_id: str) -> None:
        """Complete call was pressed: end the phone call and let its last
        words reach the transcript. Run before the call is completed, which
        would discard them. Trouble reaching the phone system is only logged:
        the call's record is safe either way."""
        provider_call_id = self._phone_call(call_id)
        if provider_call_id is None:
            return
        try:
            self._control.hang_up(provider_call_id)
        except CallControlError as exc:
            logger.warning("Could not hang up call %r: %s", call_id, exc.code)
            return
        self._telephony.wait_for_stream_drain(call_id)

    def set_hold(self, call_id: str, on_hold: bool) -> None:
        provider_call_id = self._phone_call(call_id)
        if provider_call_id is None:
            return
        direction = self._calls.get_call(call_id).direction
        try:
            self._control.set_hold(
                provider_call_id, on_hold, customer_is_caller=direction is not CallDirection.OUTBOUND
            )
        except CallControlError as exc:
            logger.warning("Could not change hold on call %r: %s", call_id, exc.code)

    def _phone_call(self, call_id: str) -> str | None:
        """The bridge's id of this call; None for any other kind of call."""
        mapping = self._telephony.mapping_for_call(call_id)
        return mapping.provider_call_id if mapping and mapping.provider == _PROVIDER else None
