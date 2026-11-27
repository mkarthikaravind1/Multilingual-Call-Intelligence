from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import Field

from app.api.audit import note_target
from app.api.dependencies import get_phone_calls
from app.api.security_dependencies import get_current_user
from app.api.v1.mappers import to_call_response
from app.api.v1.schemas import CallResponse, _Request, _Response
from app.domain.user import User
from app.services.phone_call_service import PhoneCallService, PlaceCallError

router = APIRouter(prefix="/click-to-call", tags=["calls"])

# (HTTP status, what the executive is told)
_ERRORS: dict[str, tuple[int, str]] = {
    "invalid_number": (422, "Enter the customer's full phone number."),
    "no_dial_target": (409, "Your account has no phone. Ask an administrator to add a dial target."),
    "role": (403, "Your role does not take calls."),
    "not_routable": (422, "This number cannot be called from here."),
    "destination_not_allowed": (
        422,
        "Calls to this number are not allowed from here. Ask an administrator if they should be.",
    ),
    "daily_limit": (
        429,
        "You have placed as many calls as allowed today. Ask a supervisor if you need more.",
    ),
    "executive_offline": (409, "Your phone is not online. Sign in to your softphone and try again."),
    "executive_unreachable": (409, "Your phone cannot be reached from this phone system."),
    "dial_failed": (502, "The phone system could not start the call. Try again."),
    "bridge_unavailable": (503, "The phone system is not available right now."),
}
_UNKNOWN_ERROR = (502, "The phone system could not start the call. Try again.")


class ClickToCallRequest(_Request):
    customer_number: str = Field(min_length=1, max_length=32)


class ClickToCallStatusResponse(_Response):
    available: bool
    reason: str | None = None


@router.get("", response_model=ClickToCallStatusResponse)
def click_to_call_status(
    phone_calls: PhoneCallService | None = Depends(get_phone_calls),
    user: User = Depends(get_current_user),
) -> ClickToCallStatusResponse:
    """Whether Start new call can ring real phones for this user."""
    if phone_calls is None:
        return ClickToCallStatusResponse(available=False, reason="not_configured")
    placing = phone_calls.placing_calls(user)
    return ClickToCallStatusResponse(available=placing.available, reason=placing.reason)


@router.post("", response_model=CallResponse, status_code=status.HTTP_201_CREATED)
def click_to_call(
    payload: ClickToCallRequest,
    request: Request,
    phone_calls: PhoneCallService | None = Depends(get_phone_calls),
    user: User = Depends(get_current_user),
) -> CallResponse:
    """Ring the signed-in executive's phone, then the customer's."""
    if phone_calls is None:
        raise HTTPException(status_code=503, detail=_ERRORS["bridge_unavailable"][1])
    try:
        call = phone_calls.place_call(user, payload.customer_number)
    except PlaceCallError as exc:
        code, detail = _ERRORS.get(exc.code, _UNKNOWN_ERROR)
        raise HTTPException(status_code=code, detail=detail) from exc
    note_target(request, "call", call.call_id)
    return to_call_response(call)
