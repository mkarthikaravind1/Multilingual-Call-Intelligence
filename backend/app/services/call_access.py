"""Who may change a call. Kept free of the web layer so the REST routes and
the live-call socket can share it."""

from app.domain.conversation import Conversation
from app.domain.user import CALL_TAKING_ROLES, User, UserRole

CALL_CHANGE_FORBIDDEN_DETAIL = "Only the call's executive or a supervisor can change this call."


def may_change_call(user: User, call: Conversation) -> bool:
    """Whether this member of staff may change the call (add a line, hold,
    resume, complete or hang it up, say who the customer is): its own
    executive, or any supervisor. A call no executive has taken yet (a
    phone call still ringing, say) has nobody to protect it for, so any
    member of staff may. Everyone on the staff may still read every call."""
    if user.role is UserRole.SUPERVISOR:
        return True
    if user.role not in CALL_TAKING_ROLES:
        return False
    return call.executive_user_id is None or call.executive_user_id == user.user_id
