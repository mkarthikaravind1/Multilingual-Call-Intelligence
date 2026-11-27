import hashlib
import logging

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool

from app.api.dependencies import (
    get_telephony_call_service,
    get_telephony_provider,
    get_workflow_service,
)
from app.core.config import Settings, get_settings
from app.security.stream_token import create_stream_token
from app.services.call_workflow_service import CallWorkflowService
from app.services.provider_pool import run_on_provider_pool
from app.services.telephony_call_service import TelephonyCallService
from app.telephony.provider import DialPlan, TelephonyProvider, TelephonyWebhookError

PROVIDER_NAMES = ("plivo", "asterisk")

logger = logging.getLogger(__name__)


def _public_base_url(provider_name: str, settings: Settings) -> str:
    base = (
        settings.asterisk_public_base_url
        if provider_name == "asterisk"
        else settings.plivo_public_base_url
    )
    return base.strip()


def _stream_base_url(provider_name: str, settings: Settings) -> str:
    base = (
        settings.asterisk_stream_base_url
        if provider_name == "asterisk"
        else settings.plivo_stream_base_url
    )
    return base.strip().rstrip("/")


async def _form_params(request: Request) -> dict[str, str]:
    form = await request.form()
    return {key: str(value) for key, value in form.items()}


def _webhook_url(request: Request, provider_name: str) -> str:
    base = _public_base_url(provider_name, get_settings())
    if not base:
        return str(request.url)
    # As the provider called it: the signature covers the query string too.
    query = f"?{request.url.query}" if request.url.query else ""
    return f"{base.rstrip('/')}{request.url.path}{query}"


def _dial_callback_url(request: Request, provider_name: str) -> str:
    base = _public_base_url(provider_name, get_settings()) or str(request.base_url)
    return f"{base.rstrip('/')}{request.url.path.rsplit('/', 1)[0]}/dial"


async def _check_webhook(
    request: Request,
    provider: TelephonyProvider,
    provider_name: str,
    params: dict[str, str],
) -> None:
    """403 unless the provider signed this request, and signed it only once:
    a copy of a signed webhook sent again (someone who captured one could
    otherwise replay it for ever; an answer webhook even hands out a stream
    token) is refused. Its one-time value is remembered in the live state
    store, shared by every instance."""
    if not provider.validate_signature(
        request.headers, _webhook_url(request, provider_name), params
    ):
        raise HTTPException(status_code=403, detail="Invalid webhook signature.")
    key = provider.replay_key(request.headers)
    store = getattr(request.app.state.services, "live_state_store", None)
    if key is None or store is None:
        return
    name = f"webhook_seen:{provider_name}:{hashlib.sha256(key.encode()).hexdigest()}"
    try:
        first = (
            await run_in_threadpool(store.acquire_lock, name, provider.replay_window_seconds)
            is not None
        )
    except Exception:
        # A store outage must not stop phone calls; the signature still holds.
        logger.exception("Could not check a %s webhook for a replay; accepting it", provider_name)
        return
    if not first:
        logger.warning("Refused a repeated %s webhook to %s", provider_name, request.url.path)
        raise HTTPException(status_code=403, detail="Repeated webhook.")


def _require_provider(
    provider: TelephonyProvider | None, provider_name: str
) -> TelephonyProvider:
    if provider is None:
        raise HTTPException(status_code=503, detail="Telephony provider is not configured.")
    if provider.name and provider.name != provider_name:
        # Another provider is in use: these webhooks do not exist here.
        raise HTTPException(status_code=404, detail="Not Found")
    return provider


def _provider_router(provider_name: str) -> APIRouter:
    """The webhooks of one telephony provider."""
    provider_router = APIRouter(prefix=f"/telephony/{provider_name}", tags=["telephony"])

    @provider_router.post("/answer", name=f"{provider_name}_answer")
    async def answer(
        request: Request,
        provider: TelephonyProvider | None = Depends(get_telephony_provider),
        telephony_call_service: TelephonyCallService = Depends(get_telephony_call_service),
    ) -> Response:
        provider = _require_provider(provider, provider_name)
        params = await _form_params(request)

        await _check_webhook(request, provider, provider_name, params)

        try:
            event = provider.parse_inbound_call(params)
        except TelephonyWebhookError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        route = await run_in_threadpool(telephony_call_service.route_call, event)
        call_id = await run_in_threadpool(
            telephony_call_service.start_call_from_provider, provider_name, event, route
        )

        settings = get_settings()
        stream_url = (
            f"{_stream_base_url(provider_name, settings)}"
            f"/api/v1/calls/{call_id}/telephony-stream"
            f"?token={create_stream_token(call_id, settings)}"
        )
        telephony_response = provider.build_stream_response(
            stream_url,
            DialPlan(
                targets=route.dial_targets,
                caller_id=route.caller_id,
                callback_url=_dial_callback_url(request, provider_name),
            ),
        )

        return Response(
            content=telephony_response.content, media_type=telephony_response.content_type
        )

    @provider_router.post("/dial", name=f"{provider_name}_dial")
    async def dial(
        request: Request,
        provider: TelephonyProvider | None = Depends(get_telephony_provider),
        telephony_call_service: TelephonyCallService = Depends(get_telephony_call_service),
    ) -> Response:
        """The provider's callback about the executives it rang: the one who
        picks up becomes the call's executive."""
        provider = _require_provider(provider, provider_name)
        params = await _form_params(request)

        await _check_webhook(request, provider, provider_name, params)

        try:
            event = provider.parse_dial_answer(params)
        except TelephonyWebhookError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        if event is not None:
            await run_in_threadpool(telephony_call_service.executive_answered, event)
        return Response(status_code=200)

    @provider_router.post("/status", name=f"{provider_name}_status")
    async def status(
        request: Request,
        background_tasks: BackgroundTasks,
        provider: TelephonyProvider | None = Depends(get_telephony_provider),
        telephony_call_service: TelephonyCallService = Depends(get_telephony_call_service),
        workflow_service: CallWorkflowService = Depends(get_workflow_service),
    ) -> Response:
        provider = _require_provider(provider, provider_name)
        params = await _form_params(request)

        await _check_webhook(request, provider, provider_name, params)

        try:
            event = provider.parse_call_status(params)
        except TelephonyWebhookError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        # The call's media stream is still open and may hold final buffered or
        # in-flight audio: complete after it drains, off the request path, so
        # those utterances land before post-call processing reads the call.
        # Waiting for the stream and the post-call AI work run on the
        # provider threads, not those that serve pages (see provider_pool).
        if await run_in_threadpool(telephony_call_service.call_awaiting_stream_drain, event):
            background_tasks.add_task(
                run_on_provider_pool,
                telephony_call_service.complete_after_stream_drains,
                event,
                workflow_service.process_completed_call,
            )
            return Response(status_code=200)

        # Completion is quick; post-call processing (possibly an LLM summary)
        # runs after the response so the provider callback returns promptly.
        await run_in_threadpool(
            telephony_call_service.handle_status_event,
            event,
            lambda call_id: background_tasks.add_task(
                run_on_provider_pool, workflow_service.process_completed_call, call_id
            ),
        )
        return Response(status_code=200)

    return provider_router


router = APIRouter()
for _name in PROVIDER_NAMES:
    router.include_router(_provider_router(_name))
