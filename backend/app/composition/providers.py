import logging
from collections.abc import Callable

from app.ai.llm.client import LLMClient
from app.ai.llm.groq_client import GroqLLMClient
from app.ai.llm.logged_client import LoggedLLMClient
from app.services.ai_log import AiLog
from app.ai.question.llm_provider import LLMQuestionProvider
from app.ai.question.provider import QuestionSuggestionProvider
from app.ai.question.rule_based_provider import RuleBasedQuestionProvider
from app.core.config import Settings, get_settings
from app.ai.asr.provider import ASRProvider
from app.ai.asr.local_provider import LocalASRProvider
from app.ai.asr.sarvam_provider import SarvamASRProvider
from app.ai.language.provider import LanguageIdentificationProvider
from app.ai.language.local_provider import ScriptLanguageProvider
from app.ai.language.sarvam_provider import SarvamLanguageProvider

from collections.abc import Callable, Mapping, Sequence
from app.ai.complaint.llm_provider import LLMComplaintProvider
from app.ai.complaint.provider import ComplaintDetectionProvider
from app.services.complaint_category_catalog import ComplaintCategoryCatalog
from app.ai.sentiment.llm_provider import LLMSentimentProvider
from app.ai.sentiment.provider import SentimentAnalysisProvider
from app.ai.speaker.provider import (
    DiarizationProvider,
    DiarizedSegment,
    RoleIdentificationProvider,
    SpeakerRole,
)
from app.ai.speaker.scripted_diarization_provider import ScriptedDiarizationProvider
from app.ai.speaker.static_role_provider import StaticRoleIdentificationProvider
from app.ai.summary.llm_provider import LLMPostCallSummaryProvider
from app.ai.summary.provider import SummaryGenerationProvider
from app.ai.summary.rule_based_provider import RuleBasedSummaryProvider
from app.services.conversation_coverage_repository import ConversationCoverageRepository
from app.services.in_memory_conversation_coverage_repository import (
    InMemoryConversationCoverageRepository,
)
from app.services.redis_conversation_coverage_repository import (
    RedisConversationCoverageRepository,
)
from app.services.telephony_call_mapping_repository import (
    InMemoryTelephonyCallMappingRepository,
    TelephonyCallMappingRepository,
)
from app.services.redis_telephony_call_mapping_repository import (
    RedisTelephonyCallMappingRepository,
)
from app.telephony.asterisk.provider import AsteriskTelephonyProvider
from app.telephony.plivo.provider import PlivoTelephonyProvider
from app.telephony.provider import TelephonyProvider
from app.ai.escalation.llm_provider import HybridEscalationProvider, LLMEscalationProvider
from app.ai.escalation.provider import EscalationDetectionProvider
from app.ai.escalation.rule_based_provider import RuleBasedEscalationProvider
from app.ai.emerging_complaint.llm_provider import LLMEmergingComplaintDiscoveryProvider
from app.ai.emerging_complaint.provider import EmergingComplaintDiscoveryProvider
from app.ai.emerging_complaint.rule_based_provider import (
    RuleBasedEmergingComplaintDiscoveryProvider,
)
from app.services.live_state_store import (
    InMemoryLiveStateStore,
    LiveStateStore,
    RedisLiveStateStore,
)
from app.crm.json_file_directory import JsonFileCustomerDirectory
from app.crm.provider import CustomerDirectory, NoCustomerDirectory

logger = logging.getLogger(__name__)


class UnsupportedProviderError(ValueError):
    pass


def _build_groq(model: str | None, max_retries: int | None) -> LLMClient:
    if max_retries is None:
        return GroqLLMClient(model=model)
    return GroqLLMClient(model=model, max_retries=max_retries)


_LLM_CLIENT_BUILDERS: dict[str, Callable[[str | None, int | None], LLMClient]] = {
    "groq": _build_groq,
}


# The AI log that LLM clients built here write to (see use_ai_log).
_ai_log: AiLog | None = None


def use_ai_log(log: AiLog | None) -> None:
    """Have every LLM client built from now on keep its requests in log
    (None: in no log). Called once at startup, before any provider is
    built, so that no request to the LLM goes unrecorded."""
    global _ai_log
    _ai_log = log


def create_llm_client(
    settings: Settings | None = None,
    model: str | None = None,
    max_retries: int | None = None,
) -> LLMClient:
    """max_retries: None keeps the provider's configured retries."""
    settings = settings or get_settings()
    name = settings.llm_provider.strip().lower()
    builder = _LLM_CLIENT_BUILDERS.get(name)
    if builder is None:
        raise UnsupportedProviderError(
            f"Unsupported LLM provider: {settings.llm_provider!r}. "
            f"Available: {sorted(_LLM_CLIENT_BUILDERS)}."
        )
    client = builder(model, max_retries)
    if _ai_log is not None and _ai_log.enabled:
        return LoggedLLMClient(client, _ai_log, model or settings.groq_model)
    return client


def create_question_provider(
    llm_client: LLMClient | None = None, settings: Settings | None = None
) -> QuestionSuggestionProvider:
    settings = settings or get_settings()
    if llm_client is None:
        llm_client = create_llm_client(settings)
    # QUESTION_CHECK_MODEL picks the checking model (empty: the same client).
    check_client = llm_client
    check_model = settings.question_check_model.strip()
    if settings.question_answered_check and check_model:
        try:
            check_client = create_llm_client(settings, model=check_model)
        except UnsupportedProviderError as exc:
            logger.warning("Checking suggested questions with the main LLM: %s", exc)
    # The fixed questions (translated) stand in when the LLM fails.
    return LLMQuestionProvider(
        llm_client,
        fallback=RuleBasedQuestionProvider(),
        check_answered=settings.question_answered_check,
        check_client=check_client,
    )

def _build_sarvam_asr(settings: Settings) -> ASRProvider:
    return SarvamASRProvider(settings)


def _build_local_asr(settings: Settings) -> ASRProvider:
    # Our own speech server (speech-server/) running the downloaded model.
    return LocalASRProvider(settings)


_ASR_PROVIDER_BUILDERS: dict[str, Callable[[Settings], ASRProvider]] = {
    "sarvam": _build_sarvam_asr,
    "local": _build_local_asr,
}


def create_asr_provider(settings: Settings | None = None) -> ASRProvider:
    settings = settings or get_settings()
    name = settings.asr_provider.strip().lower()
    builder = _ASR_PROVIDER_BUILDERS.get(name)
    if builder is None:
        raise UnsupportedProviderError(
            f"Unsupported ASR provider: {settings.asr_provider!r}. "
            f"Available: {sorted(_ASR_PROVIDER_BUILDERS)}."
        )
    return builder(settings)

def _build_sarvam_language(settings: Settings) -> LanguageIdentificationProvider:
    return SarvamLanguageProvider(settings)


_LANGUAGE_PROVIDER_BUILDERS: dict[
    str, Callable[[Settings], LanguageIdentificationProvider]
] = {
    "sarvam": _build_sarvam_language,
    # From the line's script: no API, no model.
    "local": lambda settings: ScriptLanguageProvider(),
}


def create_language_provider(
    settings: Settings | None = None,
) -> LanguageIdentificationProvider:
    settings = settings or get_settings()
    name = settings.language_provider.strip().lower()
    builder = _LANGUAGE_PROVIDER_BUILDERS.get(name)
    if builder is None:
        raise UnsupportedProviderError(
            f"Unsupported language provider: {settings.language_provider!r}. "
            f"Available: {sorted(_LANGUAGE_PROVIDER_BUILDERS)}."
        )
    return builder(settings)



def create_complaint_provider(
    llm_client: LLMClient | None = None,
    settings: Settings | None = None,
    catalog: ComplaintCategoryCatalog | None = None,
) -> ComplaintDetectionProvider:
    """catalog: the categories to detect (built-ins only when None)."""
    if llm_client is None:
        llm_client = create_llm_client(settings)
    return LLMComplaintProvider(llm_client, catalog)


def create_sentiment_provider(
    llm_client: LLMClient | None = None, settings: Settings | None = None
) -> SentimentAnalysisProvider:
    if llm_client is None:
        llm_client = create_llm_client(settings)
    voice_hints = settings is not None and (
        settings.voice_tone_enabled and settings.voice_tone_affects_sentiment
    )
    return LLMSentimentProvider(llm_client, voice_hints=voice_hints)

def _build_rule_based_summary(
    llm_client: LLMClient | None, settings: Settings
) -> SummaryGenerationProvider:
    return RuleBasedSummaryProvider()


def _build_llm_summary(
    llm_client: LLMClient | None, settings: Settings
) -> SummaryGenerationProvider:
    if llm_client is None:
        llm_client = create_llm_client(settings)
    return LLMPostCallSummaryProvider(llm_client)


_SUMMARY_PROVIDER_BUILDERS: dict[
    str, Callable[[LLMClient | None, Settings], SummaryGenerationProvider]
] = {
    "rule_based": _build_rule_based_summary,
    "llm": _build_llm_summary,
}


def create_summary_provider(
    llm_client: LLMClient | None = None, settings: Settings | None = None
) -> SummaryGenerationProvider:
    settings = settings or get_settings()
    name = settings.summary_provider.strip().lower()
    builder = _SUMMARY_PROVIDER_BUILDERS.get(name)
    if builder is None:
        raise UnsupportedProviderError(
            f"Unsupported summary provider: {settings.summary_provider!r}. "
            f"Available: {sorted(_SUMMARY_PROVIDER_BUILDERS)}."
        )
    return builder(llm_client, settings)

def _build_scripted_diarization(
    segments: Sequence[DiarizedSegment], settings: Settings
) -> DiarizationProvider:
    return ScriptedDiarizationProvider(segments)


def _build_pyannote_diarization(
    segments: Sequence[DiarizedSegment], settings: Settings
) -> DiarizationProvider:
    # Imported here: numpy and the pyannote stack are only installed with
    # requirements-diarization.txt (INSTALL_DIARIZATION=true).
    from app.ai.speaker.pyannote_provider import PyannoteDiarizationProvider

    return PyannoteDiarizationProvider(
        model=settings.pyannote_model,
        token=settings.huggingface_token or None,
        cpu_threads=settings.diarization_cpu_threads,
        revision=pyannote_revision(settings),
    )


# The commit of DEFAULT_PYANNOTE_MODEL this project was tested with.
DEFAULT_PYANNOTE_MODEL = "pyannote/speaker-diarization-community-1"
DEFAULT_PYANNOTE_REVISION = "3533c8cf8e369892e6b79ff1bf80f7b0286a54ee"


def pyannote_revision(settings: Settings) -> str | None:
    """PYANNOTE_MODEL_REVISION; unset, the tested commit of the default
    model (another model has none: its latest); "latest": the latest."""
    revision = settings.pyannote_model_revision.strip()
    if revision.lower() == "latest":
        return None
    if revision:
        return revision
    if settings.pyannote_model.strip() == DEFAULT_PYANNOTE_MODEL:
        return DEFAULT_PYANNOTE_REVISION
    return None


_DIARIZATION_PROVIDER_BUILDERS: dict[
    str, Callable[[Sequence[DiarizedSegment], Settings], DiarizationProvider]
] = {
    "scripted": _build_scripted_diarization,
    "pyannote": _build_pyannote_diarization,
}

def warm_up_diarization(settings: Settings | None = None) -> None:
    """Load the diarization model now, so the first live call does not wait
    for it. The pyannote pipeline is cached per process, so every provider
    built afterwards reuses it."""
    create_diarization_provider((), settings).warm_up()


def create_diarization_provider(
    segments: Sequence[DiarizedSegment], settings: Settings | None = None
) -> DiarizationProvider:
    settings = settings or get_settings()
    if not settings.diarization_enabled:
        logger.warning(
            "Diarization is disabled in configuration; the pipeline will continue without real diarization output."
        )
        return ScriptedDiarizationProvider(())

    if settings.diarization_provider.strip().lower() == "not_configured":
        raise UnsupportedProviderError(
            "Diarization provider is not configured; set diarization_provider to a valid provider."
        )

    name = settings.diarization_provider.strip().lower()
    builder = _DIARIZATION_PROVIDER_BUILDERS.get(name)
    if builder is None:
        raise UnsupportedProviderError(
            f"Unsupported diarization provider: {settings.diarization_provider!r}. "
            f"Available: {sorted(_DIARIZATION_PROVIDER_BUILDERS)}."
        )
    return builder(segments, settings)


def _build_static_roles(
    role_by_speaker: Mapping[str, SpeakerRole] | None,
    role_order: Sequence[SpeakerRole],
) -> RoleIdentificationProvider:
    if role_by_speaker is None:
        raise ValueError("role_by_speaker is required for the static role provider.")
    return StaticRoleIdentificationProvider(role_by_speaker)


def _build_session_roles(
    role_by_speaker: Mapping[str, SpeakerRole] | None,
    role_order: Sequence[SpeakerRole],
) -> RoleIdentificationProvider:
    # Live calls build one per call (see build_live_chunk_processing_service);
    # this one serves a single recording.
    from app.composition.speaker_sessions import build_session_role_provider
    from app.domain.speaker_session import SpeakerSession

    return build_session_role_provider(SpeakerSession("recording"))


_ROLE_PROVIDER_BUILDERS: dict[
    str,
    Callable[
        [Mapping[str, SpeakerRole] | None, Sequence[SpeakerRole]],
        RoleIdentificationProvider,
    ],
] = {
    "static": _build_static_roles,
    "session": _build_session_roles,
}


def create_role_provider(
    settings: Settings | None = None,
    *,
    role_by_speaker: Mapping[str, SpeakerRole] | None = None,
    role_order: Sequence[SpeakerRole] | None = None,
) -> RoleIdentificationProvider:
    settings = settings or get_settings()
    name = settings.role_provider.strip().lower()
    if name == "order_based":
        raise UnsupportedProviderError(
            "role_provider='order_based' is no longer supported; use a static role mapping or the session-scoped role registry."
        )
    builder = _ROLE_PROVIDER_BUILDERS.get(name)
    if builder is None:
        raise UnsupportedProviderError(
            f"Unsupported role provider: {settings.role_provider!r}. "
            f"Available: {sorted(_ROLE_PROVIDER_BUILDERS)}."
        )
    return builder(role_by_speaker, role_order or ())
def _build_in_memory_coverage_repository(
    settings: Settings,
) -> ConversationCoverageRepository:
    return InMemoryConversationCoverageRepository()


def _build_redis_coverage_repository(
    settings: Settings,
) -> ConversationCoverageRepository:
    return RedisConversationCoverageRepository(settings)


_COVERAGE_REPOSITORY_BUILDERS: dict[
    str, Callable[[Settings], ConversationCoverageRepository]
] = {
    "in_memory": _build_in_memory_coverage_repository,
    "redis": _build_redis_coverage_repository,
}


def create_coverage_repository(
    settings: Settings | None = None,
) -> ConversationCoverageRepository:
    settings = settings or get_settings()
    name = settings.coverage_store_provider.strip().lower()
    builder = _COVERAGE_REPOSITORY_BUILDERS.get(name)
    if builder is None:
        raise UnsupportedProviderError(
            f"Unsupported coverage store provider: {settings.coverage_store_provider!r}. "
            f"Available: {sorted(_COVERAGE_REPOSITORY_BUILDERS)}."
        )
    return builder(settings)

def _build_plivo_telephony_provider(settings: Settings) -> TelephonyProvider:
    return PlivoTelephonyProvider(settings)


def _build_asterisk_telephony_provider(settings: Settings) -> TelephonyProvider:
    return AsteriskTelephonyProvider(settings)


_TELEPHONY_PROVIDER_BUILDERS: dict[str, Callable[[Settings], TelephonyProvider]] = {
    "plivo": _build_plivo_telephony_provider,
    "asterisk": _build_asterisk_telephony_provider,
}


def create_telephony_provider(settings: Settings | None = None) -> TelephonyProvider:
    settings = settings or get_settings()
    name = settings.telephony_provider.strip().lower()
    builder = _TELEPHONY_PROVIDER_BUILDERS.get(name)
    if builder is None:
        raise UnsupportedProviderError(
            f"Unsupported telephony provider: {settings.telephony_provider!r}. "
            f"Available: {sorted(_TELEPHONY_PROVIDER_BUILDERS)}."
        )
    return builder(settings)


def _build_in_memory_call_mapping_repository(
    settings: Settings,
) -> TelephonyCallMappingRepository:
    return InMemoryTelephonyCallMappingRepository()


def _build_redis_call_mapping_repository(
    settings: Settings,
) -> TelephonyCallMappingRepository:
    return RedisTelephonyCallMappingRepository(settings)


_CALL_MAPPING_REPOSITORY_BUILDERS: dict[
    str, Callable[[Settings], TelephonyCallMappingRepository]
] = {
    "in_memory": _build_in_memory_call_mapping_repository,
    "redis": _build_redis_call_mapping_repository,
}


def create_call_mapping_repository(
    settings: Settings | None = None,
) -> TelephonyCallMappingRepository:
    settings = settings or get_settings()
    name = settings.call_mapping_store_provider.strip().lower()
    builder = _CALL_MAPPING_REPOSITORY_BUILDERS.get(name)
    if builder is None:
        raise UnsupportedProviderError(
            f"Unsupported call mapping store provider: {settings.call_mapping_store_provider!r}. "
            f"Available: {sorted(_CALL_MAPPING_REPOSITORY_BUILDERS)}."
        )
    return builder(settings)


def create_escalation_provider(
    llm_client: LLMClient | None = None, settings: Settings | None = None
) -> EscalationDetectionProvider:
    settings = settings or get_settings()
    name = settings.escalation_provider.strip().lower()
    if name == "rule_based":
        return RuleBasedEscalationProvider()
    if name == "llm":
        if llm_client is None:
            llm_client = create_llm_client(settings)
        return HybridEscalationProvider(
            RuleBasedEscalationProvider(), LLMEscalationProvider(llm_client)
        )
    raise UnsupportedProviderError(
        f"Unsupported escalation provider: {settings.escalation_provider!r}. "
        "Available: ['llm', 'rule_based']."
    )


def create_live_state_store(settings: Settings | None = None) -> LiveStateStore:
    """"in_memory" for a single API instance, "redis" when several share
    calls (open media streams, speaker roles, job locks)."""
    settings = settings or get_settings()
    name = settings.live_state_store_provider.strip().lower()
    if name == "in_memory":
        return InMemoryLiveStateStore()
    if name == "redis":
        from app.infrastructure.cache.redis_client import build_redis_client

        return RedisLiveStateStore(build_redis_client(settings), settings.live_state_key_prefix)
    raise UnsupportedProviderError(
        f"Unsupported live state store provider: {settings.live_state_store_provider!r}. "
        "Available: ['in_memory', 'redis']."
    )


def create_emerging_complaint_provider(
    llm_client: LLMClient | None = None, settings: Settings | None = None
) -> EmergingComplaintDiscoveryProvider:
    settings = settings or get_settings()
    name = settings.emerging_complaint_provider.strip().lower()
    if name == "rule_based":
        return RuleBasedEmergingComplaintDiscoveryProvider()
    if name == "llm":
        if llm_client is None:
            llm_client = create_llm_client(settings)
        return LLMEmergingComplaintDiscoveryProvider(llm_client)
    raise UnsupportedProviderError(
        f"Unsupported emerging complaint provider: {settings.emerging_complaint_provider!r}. "
        "Available: ['llm', 'rule_based']."
    )


def _build_no_customer_directory(settings: Settings) -> CustomerDirectory:
    return NoCustomerDirectory()


def _build_json_file_customer_directory(settings: Settings) -> CustomerDirectory:
    if not settings.crm_json_path.strip():
        raise UnsupportedProviderError(
            "crm_provider 'json_file' needs crm_json_path to point at the CRM file."
        )
    return JsonFileCustomerDirectory(
        settings.crm_json_path, settings.phone_default_country_code
    )


_CUSTOMER_DIRECTORY_BUILDERS: dict[str, Callable[[Settings], CustomerDirectory]] = {
    "none": _build_no_customer_directory,
    "json_file": _build_json_file_customer_directory,
}


def create_customer_directory(settings: Settings | None = None) -> CustomerDirectory:
    settings = settings or get_settings()
    name = settings.crm_provider.strip().lower()
    builder = _CUSTOMER_DIRECTORY_BUILDERS.get(name)
    if builder is None:
        raise UnsupportedProviderError(
            f"Unsupported CRM provider: {settings.crm_provider!r}. "
            f"Available: {sorted(_CUSTOMER_DIRECTORY_BUILDERS)}."
        )
    return builder(settings)