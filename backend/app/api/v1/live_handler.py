import logging
from collections.abc import Callable

from pydantic import ValidationError

from app.api.v1.live_schemas import (
    LiveAnalysisEvent,
    LiveErrorCode,
    LiveErrorEvent,
    LiveEvent,
    LiveUtteranceMessage,
)
from app.api.v1.mappers import to_analysis_response, to_utterance
from app.services.call_access import CALL_CHANGE_FORBIDDEN_DETAIL, may_change_call
from app.domain.conversation import ConversationAlreadyCompletedError
from app.domain.user import User
from app.services.call_service import CallService
from app.services.call_workflow_service import CallWorkflowService
from app.services.conversation_service import ConversationNotFoundError
from app.services.live_analysis_scheduler import LiveAnalysisScheduler

logger = logging.getLogger(__name__)


class LiveCallHandler:
    def __init__(
        self,
        call_service: CallService,
        workflow_service: CallWorkflowService,
        category_names: Callable[[str], str] | None = None,
        hand_line_scheduler: LiveAnalysisScheduler | None = None,
    ) -> None:
        self._call_service = call_service
        self._workflow_service = workflow_service
        # Analyses typed lines in the background; None: at once.
        self._hand_line_scheduler = hand_line_scheduler
        # A complaint category's stored name -> the one it has now.
        self._category_names = category_names

    def open(self, call_id: str) -> LiveErrorEvent | None:
        try:
            self._call_service.get_call(call_id)
        except ConversationNotFoundError as exc:
            return _error(call_id, LiveErrorCode.CALL_NOT_FOUND, str(exc))
        return None

    def revision(self, call_id: str) -> str | None:
        return self._workflow_service.live_revision(call_id)

    def snapshot(self, call_id: str) -> LiveEvent:
        """The call's current analysis, pushed when it changed elsewhere
        (e.g. speech from the telephony stream). Never runs the AI providers."""
        try:
            conversation = self._call_service.get_call(call_id)
            result = self._workflow_service.analyze_call(call_id)
        except ConversationNotFoundError as exc:
            return _error(call_id, LiveErrorCode.CALL_NOT_FOUND, str(exc))
        except Exception:
            logger.exception("Reading the live analysis failed for call %r", call_id)
            return _error(
                call_id,
                LiveErrorCode.INTERNAL_ERROR,
                "Could not refresh the analysis.",
            )
        latest = conversation.latest_utterance
        analysis = to_analysis_response(call_id, result, self._category_names)
        return LiveAnalysisEvent(
            utterance_id="" if latest is None else latest.utterance_id,
            **analysis.model_dump(),
        )

    def handle(
        self, call_id: str, raw_message: str | None, user: User | None = None
    ) -> LiveEvent:
        """user: who sent the line. Everyone on the staff may watch a call,
        but only those who may change it (see may_change_call) add lines."""
        if raw_message is None:
            return _error(
                call_id,
                LiveErrorCode.INVALID_MESSAGE,
                "Only text messages containing JSON are supported.",
            )

        try:
            message = LiveUtteranceMessage.model_validate_json(raw_message)
        except ValidationError as exc:
            return _error(call_id, LiveErrorCode.INVALID_MESSAGE, _describe(exc))

        if user is not None:
            try:
                allowed = may_change_call(user, self._call_service.get_call(call_id))
            except ConversationNotFoundError as exc:
                return _error(call_id, LiveErrorCode.CALL_NOT_FOUND, str(exc))
            if not allowed:
                return _error(call_id, LiveErrorCode.FORBIDDEN, CALL_CHANGE_FORBIDDEN_DETAIL)

        try:
            if self._hand_line_scheduler is not None:
                result = self._hand_line_scheduler.process_hand_line(
                    call_id, to_utterance(message)
                )
            else:
                result = self._workflow_service.process_utterance(
                    call_id, to_utterance(message)
                )
        except ConversationNotFoundError as exc:
            return _error(call_id, LiveErrorCode.CALL_NOT_FOUND, str(exc))
        except ConversationAlreadyCompletedError:
            return _error(call_id, LiveErrorCode.INVALID_UTTERANCE, "The call has already ended.")
        except ValueError as exc:
            return _error(call_id, LiveErrorCode.INVALID_UTTERANCE, str(exc))
        except Exception:
            logger.exception("Live analysis failed for call %r", call_id)
            return _error(
                call_id,
                LiveErrorCode.INTERNAL_ERROR,
                "Analysis failed. Please try again.",
            )

        analysis = to_analysis_response(call_id, result, self._category_names)
        return LiveAnalysisEvent(
            utterance_id=message.utterance_id, **analysis.model_dump()
        )


def _error(call_id: str, code: LiveErrorCode, message: str) -> LiveErrorEvent:
    return LiveErrorEvent(code=code, call_id=call_id, message=message)


def _describe(exc: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(part) for part in error['loc']) or 'message'}: {error['msg']}"
        for error in exc.errors()
    )