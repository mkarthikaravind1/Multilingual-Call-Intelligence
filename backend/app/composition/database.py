import logging
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.domain.active_improvement_repository import ActiveImprovementRepository
from app.domain.complaint_customer_history_repository import (
    ComplaintCustomerHistoryRepository,
)
from app.domain.complaint_lifecycle_repository import ComplaintLifecycleRepository
from app.domain.improvement_candidate_repository import ImprovementCandidateRepository
from app.domain.improvement_usage_repository import ImprovementUsageRepository
from app.domain.learning_evidence_repository import LearningEvidenceRepository
from app.domain.learning_feedback_repository import LearningFeedbackRepository
from app.domain.learning_observation_repository import LearningObservationRepository
from app.infrastructure.database.engine import build_engine, build_session_factory
from app.infrastructure.database.repositories.active_improvement_repository import (
    PostgresActiveImprovementRepository,
)
from app.infrastructure.database.repositories.complaint_customer_history_repository import (
    PostgresComplaintCustomerHistoryRepository,
)
from app.infrastructure.database.repositories.complaint_lifecycle_repository import (
    PostgresComplaintLifecycleRepository,
)
from app.infrastructure.database.repositories.conversation_coverage_repository import (
    PostgresConversationCoverageRepository,
)
from app.infrastructure.database.repositories.conversation_repository import (
    PostgresConversationRepository,
)
from app.infrastructure.database.repositories.customer_summary_delivery_repository import (
    PostgresCustomerSummaryDeliveryRepository,
)
from app.infrastructure.database.repositories.improvement_candidate_repository import (
    PostgresImprovementCandidateRepository,
)
from app.infrastructure.database.repositories.improvement_usage_repository import (
    PostgresImprovementUsageRepository,
)
from app.infrastructure.database.repositories.learning_evidence_repository import (
    PostgresLearningEvidenceRepository,
)
from app.infrastructure.database.repositories.learning_feedback_repository import (
    PostgresLearningFeedbackRepository,
)
from app.infrastructure.database.repositories.learning_observation_repository import (
    PostgresLearningObservationRepository,
)
from app.infrastructure.database.repositories.post_call_summary_repository import (
    PostgresPostCallSummaryRepository,
)
from app.services.conversation_coverage_repository import ConversationCoverageRepository
from app.services.conversation_repository import ConversationRepository
from app.services.customer_summary_repository import CustomerSummaryDeliveryRepository
from app.services.post_call_summary_repository import PostCallSummaryRepository
from app.domain.user_repository import UserRepository
from app.infrastructure.database.repositories.user_repository import (
    PostgresUserRepository,
)
from app.infrastructure.database.repositories.call_customer_repository import (
    PostgresCallCustomerRepository,
)
from app.services.call_customer_repository import CallCustomerRepository
from app.infrastructure.database.repositories.escalation_repository import (
    PostgresEscalationRepository,
)
from app.services.escalation_repository import EscalationRepository
from app.infrastructure.database.repositories.call_listing_query import (
    PostgresCallListingQuery,
)
from app.services.call_listing import CallListingQuery
from app.infrastructure.database.repositories.emerging_complaint_repository import (
    PostgresEmergingComplaintRepository,
)
from app.services.emerging_complaint_repository import EmergingComplaintRepository
from app.infrastructure.database.repositories.price_list_repository import (
    PostgresPriceListRepository,
)
from app.services.price_list_repository import PriceListRepository
from app.domain.location import LocationRepository
from app.infrastructure.database.repositories.report_source import PostgresReportSource
from app.infrastructure.database.repositories.communication_rating_repository import (
    PostgresCommunicationRatingRepository,
)
from app.services.communication_rating_service import CommunicationRatingRepository
from app.services.reporting import ReportSource
from app.infrastructure.database.repositories.call_alert_repository import (
    PostgresCallAlertRepository,
    PostgresQuestionOutcomeRepository,
)
from app.services.call_alerts import CallAlertRepository, QuestionOutcomeRepository
from app.services.recording_archive import RecordingArchive, RecordingRepository
from app.infrastructure.database.repositories.recording_repository import (
    PostgresRecordingRepository,
)
from app.domain.managed_category import ManagedCategoryRepository
from app.infrastructure.database.repositories.managed_category_repository import (
    PostgresManagedCategoryRepository,
)
from app.infrastructure.database.repositories.log_repositories import (
    PostgresAiLogRepository,
    PostgresAuditLogRepository,
)
from app.infrastructure.database.repositories.data_safety_repositories import (
    PostgresBackupRepository,
    PostgresTranscriptArchiveRepository,
)
from app.services.database_backup import BackupRepository
from app.services.offsite_archive import TranscriptArchiveRepository
from app.infrastructure.database.repositories.report_layout_repository import (
    PostgresReportLayoutRepository,
)
from app.services.report_layout import ReportLayoutRepository
from app.domain.call_number import CallNumbers
from app.infrastructure.database.repositories.call_erasure import PostgresCallErasure
from app.infrastructure.database.repositories.call_numbers import PostgresCallNumbers
from app.services.ai_log import AiLogRepository
from app.services.audit_log import AuditLogRepository
from app.infrastructure.database.repositories.location_repository import (
    PostgresLocationRepository,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PostgresRepositories:
    """Every repository implementation backed by PostgreSQL, sharing one
    session factory (and therefore one engine/connection pool)."""

    conversation: ConversationRepository
    conversation_coverage: ConversationCoverageRepository
    learning_evidence: LearningEvidenceRepository
    learning_observation: LearningObservationRepository
    learning_feedback: LearningFeedbackRepository
    improvement_candidate: ImprovementCandidateRepository
    active_improvement: ActiveImprovementRepository
    improvement_usage: ImprovementUsageRepository
    complaint_lifecycle: ComplaintLifecycleRepository
    complaint_customer_history: ComplaintCustomerHistoryRepository
    customer_summary_delivery: CustomerSummaryDeliveryRepository
    post_call_summary: PostCallSummaryRepository
    user: UserRepository
    call_customer: CallCustomerRepository
    escalation: EscalationRepository
    emerging_complaint: EmergingComplaintRepository
    managed_category: ManagedCategoryRepository | None = None
    price_list: PriceListRepository | None = None
    location: LocationRepository | None = None
    # Read model over calls, their complaints and their summaries.
    report_source: ReportSource | None = None
    call_alert: CallAlertRepository | None = None
    question_outcome: QuestionOutcomeRepository | None = None
    recording: RecordingRepository | None = None
    audit_log: AuditLogRepository | None = None
    ai_log: AiLogRepository | None = None
    transcript_archive: TranscriptArchiveRepository | None = None
    backup: BackupRepository | None = None
    report_layout: ReportLayoutRepository | None = None
    call_numbers: CallNumbers | None = None
    communication_rating: CommunicationRatingRepository | None = None
    # Read model over conversations, customers, escalations and complaints.
    call_listing: CallListingQuery | None = None
    # Removes calls and all stored about them (retention, erasure).
    call_erasure: PostgresCallErasure | None = None
    session_factory: sessionmaker[Session] | None = None

    def ping(self) -> None:
        """Raise if the database cannot be reached (readiness checks)."""
        if self.session_factory is None:
            return
        with self.session_factory() as session:
            session.execute(text("SELECT 1"))

def build_postgres_repositories(
    session_factory: sessionmaker[Session],
) -> PostgresRepositories:
    return PostgresRepositories(
        conversation=PostgresConversationRepository(session_factory),
        conversation_coverage=PostgresConversationCoverageRepository(session_factory),
        learning_evidence=PostgresLearningEvidenceRepository(session_factory),
        learning_observation=PostgresLearningObservationRepository(session_factory),
        learning_feedback=PostgresLearningFeedbackRepository(session_factory),
        improvement_candidate=PostgresImprovementCandidateRepository(session_factory),
        active_improvement=PostgresActiveImprovementRepository(session_factory),
        improvement_usage=PostgresImprovementUsageRepository(session_factory),
        complaint_lifecycle=PostgresComplaintLifecycleRepository(session_factory),
        complaint_customer_history=PostgresComplaintCustomerHistoryRepository(session_factory),
        customer_summary_delivery=PostgresCustomerSummaryDeliveryRepository(session_factory),
        post_call_summary=PostgresPostCallSummaryRepository(session_factory),
        user=PostgresUserRepository(session_factory),
        call_customer=PostgresCallCustomerRepository(session_factory),
        escalation=PostgresEscalationRepository(session_factory),
        emerging_complaint=PostgresEmergingComplaintRepository(session_factory),
        managed_category=PostgresManagedCategoryRepository(session_factory),
        call_listing=PostgresCallListingQuery(session_factory),
        price_list=PostgresPriceListRepository(session_factory),
        location=PostgresLocationRepository(session_factory),
        report_source=PostgresReportSource(session_factory),
        call_alert=PostgresCallAlertRepository(session_factory),
        question_outcome=PostgresQuestionOutcomeRepository(session_factory),
        recording=PostgresRecordingRepository(session_factory),
        audit_log=PostgresAuditLogRepository(session_factory),
        ai_log=PostgresAiLogRepository(session_factory),
        transcript_archive=PostgresTranscriptArchiveRepository(session_factory),
        backup=PostgresBackupRepository(session_factory),
        report_layout=PostgresReportLayoutRepository(session_factory),
        call_numbers=PostgresCallNumbers(session_factory),
        communication_rating=PostgresCommunicationRatingRepository(session_factory),
        call_erasure=PostgresCallErasure(session_factory),
        session_factory=session_factory,
    )


def build_production_repositories(settings: Settings | None = None) -> PostgresRepositories:
    """Entry point used by the application at startup. Raises
    DatabaseNotConfiguredError (see app.infrastructure.database.engine) if
    DATABASE_URL is missing — production never falls back to in-memory."""
    settings = settings or get_settings()
    engine = build_engine(settings)
    _warn_if_superuser(engine)
    session_factory = build_session_factory(engine)
    return build_postgres_repositories(session_factory)


def _warn_if_superuser(engine) -> None:
    """A warning when the API connects as a database superuser: any bug that
    let someone run SQL would then control the whole database server. The
    API should use a role that only reads and writes rows (see
    deploy/postgres/create-app-role.sh). Only a warning: refusing to start
    would stop deployments that have not made that role yet."""
    if engine.dialect.name != "postgresql":
        return
    try:
        with engine.connect() as connection:
            superuser = connection.execute(
                text("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
            ).scalar()
    except Exception:
        logger.warning("Could not check the database role the API connects as", exc_info=True)
        return
    if superuser:
        logger.warning(
            "The API connects to the database as a superuser. Use a role that can only "
            "read and write rows (deploy/postgres/create-app-role.sh) and keep the owner "
            "for migrations (MIGRATION_DATABASE_URL)."
        )