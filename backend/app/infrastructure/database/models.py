"""SQLAlchemy ORM models (persistence layer).

These mirror the domain dataclasses in app.domain / app.services but are a
separate set of classes: the domain layer must never import SQLAlchemy, and
these models carry no business logic. Repositories map ORM <-> domain.
"""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import false as sa_false, func

from app.infrastructure.database.base import Base


class ConversationModel(Base):
    __tablename__ = "conversations"

    call_id: Mapped[str] = mapped_column(String, primary_key=True)
    # Indexed: the live view reads the calls in progress every few seconds.
    status: Mapped[str] = mapped_column(String, nullable=False, index=True)
    start_time: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    end_time: Mapped[float | None] = mapped_column(Float, nullable=True)
    # Persistence-only: orders call history; not part of the domain model.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )
    # NULL: not recorded (see Conversation).
    direction: Mapped[str | None] = mapped_column(String, nullable=True)
    location_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    executive_user_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    # Each time the call was on hold: [{"started_at": ..., "ended_at": ...}],
    # ended_at null while the hold is on. NULL: never.
    holds: Mapped[list[dict] | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    # Raised by one on every save; a save from an older copy is refused
    # (see Conversation.version).
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")

    utterances: Mapped[list["UtteranceModel"]] = relationship(
        back_populates="conversation",
        cascade="all, delete-orphan",
        order_by="UtteranceModel.start_time, UtteranceModel.utterance_id",
    )


class UtteranceModel(Base):
    __tablename__ = "utterances"

    utterance_id: Mapped[str] = mapped_column(String, primary_key=True)
    call_id: Mapped[str] = mapped_column(
        String, ForeignKey("conversations.call_id", ondelete="CASCADE"), nullable=False
    )
    transcript: Mapped[str] = mapped_column(Text, nullable=False)
    speaker_role: Mapped[str] = mapped_column(String, nullable=False)
    languages: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    start_time: Mapped[float] = mapped_column(Float, nullable=False)
    end_time: Mapped[float] = mapped_column(Float, nullable=False)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    # The line's tone (a SentimentLabel); NULL until it is rated.
    sentiment: Mapped[str | None] = mapped_column(String, nullable=True)
    sentiment_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    # The complaint categories the line raises; NULL when none (or not
    # analysed yet). More than one: the line covers several issues.
    complaint_categories: Mapped[list[str] | None] = mapped_column(
        JSON(none_as_null=True), nullable=True
    )
    # How the line sounded: its voice cue (calm, raised, agitated; NULL
    # before the speaker has a baseline) and the numbers behind it (NULL
    # when not measured).
    voice_cue: Mapped[str | None] = mapped_column(String(16), nullable=True)
    voice_features: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    sentiment_voice_adjusted: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=sa_false()
    )

    conversation: Mapped["ConversationModel"] = relationship(back_populates="utterances")

    __table_args__ = (Index("ix_utterances_call_id", "call_id"),)


class ConversationCoverageModel(Base):
    __tablename__ = "conversation_coverages"

    call_id: Mapped[str] = mapped_column(String, primary_key=True)

    complaints: Mapped[list["ComplaintCoverageModel"]] = relationship(
        back_populates="conversation_coverage",
        cascade="all, delete-orphan",
    )


class ComplaintCoverageModel(Base):
    __tablename__ = "complaint_coverages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    call_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("conversation_coverages.call_id", ondelete="CASCADE"),
        nullable=False,
    )
    category: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    detected_at: Mapped[float | None] = mapped_column(Float, nullable=True)

    conversation_coverage: Mapped["ConversationCoverageModel"] = relationship(
        back_populates="complaints"
    )

    __table_args__ = (
        UniqueConstraint("call_id", "category", name="uq_coverage_call_category"),
        Index("ix_complaint_coverages_call_id", "call_id"),
    )


class LearningEvidenceModel(Base):
    __tablename__ = "learning_evidence"

    evidence_id: Mapped[str] = mapped_column(String, primary_key=True)
    call_id: Mapped[str] = mapped_column(String, nullable=False)
    evidence_type: Mapped[str] = mapped_column(String, nullable=False)
    component: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    expected_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    actual_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    human_correction: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[float] = mapped_column(Float, nullable=False)

    __table_args__ = (Index("ix_learning_evidence_call_id", "call_id"),)


class LearningObservationModel(Base):
    __tablename__ = "learning_observations"

    observation_id: Mapped[str] = mapped_column(String, primary_key=True)
    call_id: Mapped[str] = mapped_column(String, nullable=False)
    component: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    predicted_value: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    created_at: Mapped[float] = mapped_column(Float, nullable=False)
    entity_id: Mapped[str | None] = mapped_column(String, nullable=True)

    __table_args__ = (Index("ix_learning_observations_call_id", "call_id"),)


class LearningFeedbackModel(Base):
    __tablename__ = "learning_feedback"

    feedback_id: Mapped[str] = mapped_column(String, primary_key=True)
    observation_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("learning_observations.observation_id", ondelete="CASCADE"),
        nullable=False,
    )
    feedback_type: Mapped[str] = mapped_column(String, nullable=False)
    corrected_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    outcome: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[float] = mapped_column(Float, nullable=False)
    call_id: Mapped[str | None] = mapped_column(String, nullable=True)
    original_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str] = mapped_column(String, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String, nullable=True)

    __table_args__ = (
        Index("ix_learning_feedback_observation_id", "observation_id"),
        Index("ix_learning_feedback_call_id", "call_id"),
    )


class ImprovementCandidateModel(Base):
    __tablename__ = "improvement_candidates"

    candidate_id: Mapped[str] = mapped_column(String, primary_key=True)
    improvement_type: Mapped[str] = mapped_column(String, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    evidence: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    occurrence_count: Mapped[int] = mapped_column(Integer, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[float] = mapped_column(Float, nullable=False)
    reviewed_at: Mapped[float | None] = mapped_column(Float, nullable=True)

    spec_component: Mapped[str | None] = mapped_column(String, nullable=True)
    spec_current_behavior: Mapped[str | None] = mapped_column(Text, nullable=True)
    spec_proposed_behavior: Mapped[str | None] = mapped_column(Text, nullable=True)
    spec_reason: Mapped[str | None] = mapped_column(Text, nullable=True)


class ActiveImprovementModel(Base):
    __tablename__ = "active_improvements"

    improvement_id: Mapped[str] = mapped_column(String, primary_key=True)
    candidate_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("improvement_candidates.candidate_id", ondelete="CASCADE"),
        nullable=False,
    )
    component: Mapped[str] = mapped_column(String, nullable=False)

    spec_component: Mapped[str] = mapped_column(String, nullable=False)
    spec_current_behavior: Mapped[str] = mapped_column(Text, nullable=False)
    spec_proposed_behavior: Mapped[str] = mapped_column(Text, nullable=False)
    spec_reason: Mapped[str] = mapped_column(Text, nullable=False)

    status: Mapped[str] = mapped_column(String, nullable=False)
    activated_at: Mapped[float] = mapped_column(Float, nullable=False)
    deactivated_at: Mapped[float | None] = mapped_column(Float, nullable=True)

    __table_args__ = (Index("ix_active_improvements_candidate_id", "candidate_id"),)


class ImprovementUsageModel(Base):
    __tablename__ = "improvement_usages"

    usage_id: Mapped[str] = mapped_column(String, primary_key=True)
    improvement_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("active_improvements.improvement_id", ondelete="CASCADE"),
        nullable=False,
    )
    candidate_id: Mapped[str] = mapped_column(String, nullable=False)
    call_id: Mapped[str] = mapped_column(String, nullable=False)
    component: Mapped[str] = mapped_column(String, nullable=False)
    output_value: Mapped[str] = mapped_column(Text, nullable=False)
    used_at: Mapped[float] = mapped_column(Float, nullable=False)

    __table_args__ = (
        Index("ix_improvement_usages_improvement_id", "improvement_id"),
        Index("ix_improvement_usages_call_id", "call_id"),
    )


class ComplaintLifecycleRecordModel(Base):
    __tablename__ = "complaint_lifecycle_records"

    complaint_id: Mapped[str] = mapped_column(String, primary_key=True)
    call_id: Mapped[str] = mapped_column(String, nullable=False)
    category: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False)
    first_detected_at: Mapped[float] = mapped_column(Float, nullable=False)
    last_updated_at: Mapped[float] = mapped_column(Float, nullable=False)
    follow_up_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    customer_id: Mapped[str | None] = mapped_column(String, nullable=True)

    __table_args__ = (
        Index("ix_complaint_lifecycle_call_id", "call_id"),
        Index("ix_complaint_lifecycle_customer_id", "customer_id"),
        Index("ix_complaint_lifecycle_status", "status"),
    )


class ComplaintLifecycleEventModel(Base):
    # Append-only history of a complaint's status changes. No foreign key
    # to the records table.
    __tablename__ = "complaint_lifecycle_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    complaint_id: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False)
    at: Mapped[float] = mapped_column(Float, nullable=False)
    actor: Mapped[str] = mapped_column(String, nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (Index("ix_complaint_lifecycle_events_complaint_id", "complaint_id"),)


class CustomerSummaryDeliveryModel(Base):
    __tablename__ = "customer_summary_deliveries"

    delivery_id: Mapped[str] = mapped_column(String, primary_key=True)
    customer_id: Mapped[str] = mapped_column(String, nullable=False)
    call_id: Mapped[str] = mapped_column(String, nullable=False)
    channel: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    provider: Mapped[str | None] = mapped_column(String, nullable=True)
    provider_message_id: Mapped[str | None] = mapped_column(String, nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[float] = mapped_column(Float, nullable=False)
    updated_at: Mapped[float] = mapped_column(Float, nullable=False)
    failure_reason: Mapped[str | None] = mapped_column(String, nullable=True)
    last_error: Mapped[str | None] = mapped_column(String, nullable=True)

    __table_args__ = (
        Index("ix_customer_summary_deliveries_call_id", "call_id"),
        Index("ix_customer_summary_deliveries_customer_id", "customer_id"),
        Index("ix_customer_summary_deliveries_idempotency_key", "idempotency_key"),
    )


class PostCallSummaryModel(Base):
    # Keyed by call_id without a foreign key (from when saving a call
    # deleted and re-inserted its row, which must not remove the summary).
    __tablename__ = "post_call_summaries"

    call_id: Mapped[str] = mapped_column(String, primary_key=True)
    overall_summary: Mapped[str] = mapped_column(Text, nullable=False)
    customer_summary: Mapped[str] = mapped_column(Text, nullable=False)
    languages: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    sentiment_label: Mapped[str] = mapped_column(String, nullable=False)
    sentiment_confidence: Mapped[float] = mapped_column(Float, nullable=False)
    sentiment_evidence: Mapped[str] = mapped_column(Text, nullable=False)
    complaints: Mapped[list[dict]] = mapped_column(JSON, nullable=False)
    unresolved_issues: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    actions_promised: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    follow_up_required: Mapped[bool] = mapped_column(Boolean, nullable=False)
    service_estimate: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    sms_concern: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    sms_next_step: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class UserModel(Base):
    __tablename__ = "users"

    user_id: Mapped[str] = mapped_column(String, primary_key=True)
    email: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(String, nullable=False)
    role: Mapped[str] = mapped_column(String, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[float] = mapped_column(Float, nullable=False)
    # Sessions signed in before this no longer count (see User).
    password_changed_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    display_name: Mapped[str | None] = mapped_column(String, nullable=True)
    location_id: Mapped[str | None] = mapped_column(String, nullable=True)
    dial_target: Mapped[str | None] = mapped_column(String, nullable=True, unique=True)
    # Raised by one on sign-out (see User.token_version).
    token_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )

    __table_args__ = (Index("ix_users_email", "email"),)


class CallAlertModel(Base):
    # One row per call, type and subject (see CallAlert). No foreign key,
    # like the other per-call records.
    __tablename__ = "call_alerts"

    call_id: Mapped[str] = mapped_column(String, primary_key=True)
    alert_type: Mapped[str] = mapped_column(String, primary_key=True)
    subject: Mapped[str] = mapped_column(String, primary_key=True)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    raised_at: Mapped[float] = mapped_column(Float, nullable=False)
    cleared_at: Mapped[float | None] = mapped_column(Float, nullable=True)


class QuestionOutcomeModel(Base):
    # One row per call and suggested question (see QuestionOutcome).
    __tablename__ = "question_outcomes"

    call_id: Mapped[str] = mapped_column(String, primary_key=True)
    question: Mapped[str] = mapped_column(Text, primary_key=True)
    target_category: Mapped[str] = mapped_column(String, nullable=False)
    outcome: Mapped[str] = mapped_column(String, nullable=False)
    user_id: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[float] = mapped_column(Float, nullable=False)


class CallRecordingModel(Base):
    # Where a call's encrypted recording is and when it is to be removed
    # (see app.services.recording_archive). No foreign key, like the other
    # per-call records.
    __tablename__ = "call_recordings"

    call_id: Mapped[str] = mapped_column(String, primary_key=True)
    file_name: Mapped[str] = mapped_column(String, nullable=False)
    duration_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sample_rate: Mapped[int] = mapped_column(Integer, nullable=False)
    channels: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[float] = mapped_column(Float, nullable=False)
    delete_after: Mapped[float] = mapped_column(Float, nullable=False, index=True)
    deleted_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    # The encrypted file's SHA-256, its copy off the server and its last
    # integrity check (see app.services.offsite_archive).
    sha256: Mapped[str | None] = mapped_column(String, nullable=True)
    archive_key: Mapped[str | None] = mapped_column(String, nullable=True)
    archived_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    verified_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    integrity: Mapped[str | None] = mapped_column(String, nullable=True)


class TranscriptArchiveModel(Base):
    # One row per call whose transcript has been copied off the server.
    __tablename__ = "transcript_archives"

    call_id: Mapped[str] = mapped_column(String, primary_key=True)
    archive_key: Mapped[str] = mapped_column(String, nullable=False)
    sha256: Mapped[str] = mapped_column(String, nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    archived_at: Mapped[float] = mapped_column(Float, nullable=False)


class DatabaseBackupModel(Base):
    # Every database backup tried: where it went, or why it failed.
    __tablename__ = "database_backups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    started_at: Mapped[float] = mapped_column(Float, nullable=False, index=True)
    finished_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False)
    archive_key: Mapped[str | None] = mapped_column(String, nullable=True)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    sha256: Mapped[str | None] = mapped_column(String, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # When retention removed the file from the storage; NULL while kept.
    removed_at: Mapped[float | None] = mapped_column(Float, nullable=True)


class ReportLayoutModel(Base):
    # How the complaint report is laid out when exported, as an
    # administrator set it. One row (key "complaint_report").
    __tablename__ = "report_layouts"

    key: Mapped[str] = mapped_column(String, primary_key=True)
    layout: Mapped[dict] = mapped_column(JSON, nullable=False)
    updated_at: Mapped[float] = mapped_column(Float, nullable=False)
    updated_by: Mapped[str | None] = mapped_column(String, nullable=True)


class RecordingPlayModel(Base):
    # Append-only: each time someone listened to a recording.
    __tablename__ = "recording_plays"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    call_id: Mapped[str] = mapped_column(String, nullable=False, index=True)
    user_id: Mapped[str] = mapped_column(String, nullable=False)
    played_at: Mapped[float] = mapped_column(Float, nullable=False)


class AuditLogModel(Base):
    # Append-only: who did what, and when. Rows are removed by the
    # retention sweep only.
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    occurred_at: Mapped[float] = mapped_column(Float, nullable=False, index=True)
    user_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    role: Mapped[str | None] = mapped_column(String, nullable=True)
    action: Mapped[str] = mapped_column(String, nullable=False, index=True)
    method: Mapped[str] = mapped_column(String, nullable=False)
    path: Mapped[str] = mapped_column(String, nullable=False)
    target_type: Mapped[str | None] = mapped_column(String, nullable=True)
    target_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    status_code: Mapped[int] = mapped_column(Integer, nullable=False)
    ip_address: Mapped[str | None] = mapped_column(String, nullable=True)
    request_id: Mapped[str | None] = mapped_column(String, nullable=True)
    detail: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class AiLogModel(Base):
    # One row per request to the LLM. prompt and answer are NULL when
    # AI_LOG_MODE keeps the details only.
    __tablename__ = "ai_inference_log"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    call_id: Mapped[str | None] = mapped_column(String, nullable=True)
    task: Mapped[str] = mapped_column(String, nullable=False)
    model: Mapped[str] = mapped_column(String, nullable=False)
    started_at: Mapped[float] = mapped_column(Float, nullable=False, index=True)
    duration_ms: Mapped[float] = mapped_column(Float, nullable=False)
    outcome: Mapped[str] = mapped_column(String, nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    answer: Mapped[str | None] = mapped_column(Text, nullable=True)
    prompt_chars: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    answer_chars: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    prompt_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completion_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (Index("ix_ai_inference_log_call_started", "call_id", "started_at"),)


class LocationModel(Base):
    __tablename__ = "locations"

    location_id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    phone_number: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[float] = mapped_column(Float, nullable=False)


class CallCustomerModel(Base):
    # Keyed by call_id without a foreign key (from when saving a call
    # deleted and re-inserted its row, which must not remove this link).
    __tablename__ = "call_customers"

    call_id: Mapped[str] = mapped_column(String, primary_key=True)
    caller_number: Mapped[str | None] = mapped_column(String, nullable=True)
    customer_id: Mapped[str | None] = mapped_column(String, nullable=True)
    vehicle_id: Mapped[str | None] = mapped_column(String, nullable=True)
    updated_at: Mapped[float] = mapped_column(Float, nullable=False)
    # Snapshot of the CRM record, for listing and searching calls.
    customer_name: Mapped[str | None] = mapped_column(String, nullable=True)
    vehicle_registration: Mapped[str | None] = mapped_column(String, nullable=True)

    __table_args__ = (
        Index("ix_call_customers_customer_id", "customer_id"),
        Index("ix_call_customers_caller_number", "caller_number"),
    )


class EscalationModel(Base):
    # One row per escalated call, keyed by call_id without a foreign key
    # (from when saving a call deleted and re-inserted its row).
    __tablename__ = "escalations"

    call_id: Mapped[str] = mapped_column(String, primary_key=True)
    level: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False)
    signals: Mapped[list[dict]] = mapped_column(JSON, nullable=False)
    first_detected_at: Mapped[float] = mapped_column(Float, nullable=False)
    updated_at: Mapped[float] = mapped_column(Float, nullable=False)
    acknowledged_by: Mapped[str | None] = mapped_column(String, nullable=True)
    acknowledged_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(String, nullable=True)
    resolved_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (Index("ix_escalations_status", "status"),)


class ManagedCategoryModel(Base):
    # One row per complaint category an administrator has decided
    # something about (see ManagedCategory).
    __tablename__ = "managed_complaint_categories"

    key: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    former_names: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    retired_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    updated_at: Mapped[float] = mapped_column(Float, nullable=False)
    updated_by: Mapped[str | None] = mapped_column(String, nullable=True)


class EmergingComplaintCandidateModel(Base):
    # One row per discovered theme; candidate ids are stable, so each
    # discovery run updates the same row.
    __tablename__ = "emerging_complaint_candidates"

    candidate_id: Mapped[str] = mapped_column(String, primary_key=True)
    proposed_name: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    evidence: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    call_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    occurrence_count: Mapped[int] = mapped_column(Integer, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    related_category: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False)
    first_seen_at: Mapped[float] = mapped_column(Float, nullable=False)
    last_seen_at: Mapped[float] = mapped_column(Float, nullable=False)
    reviewed_by: Mapped[str | None] = mapped_column(String, nullable=True)
    reviewed_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The complaint category an accepted theme is detected as.
    category_name: Mapped[str | None] = mapped_column(String, nullable=True)
    category_description: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        Index("ix_emerging_complaint_candidates_status", "status"),
        # Two accepted themes may not share a category name (ignoring case),
        # even when accepted at once on different API instances.
        Index(
            "uq_emerging_complaint_candidates_accepted_category",
            func.lower(category_name),
            unique=True,
            postgresql_where=text("status = 'accepted'"),
            sqlite_where=text("status = 'accepted'"),
        ),
    )


class PriceListVersionModel(Base):
    # Every saved version of the price list; the newest is in use. Rows and
    # settings are kept as JSON exactly as the supervisor gave them.
    __tablename__ = "price_list_versions"

    version_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[float] = mapped_column(Float, nullable=False)
    created_by: Mapped[str | None] = mapped_column(String, nullable=True)
    source: Mapped[str] = mapped_column(String, nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False)
    settings: Mapped[dict] = mapped_column(JSON, nullable=False)
    rows: Mapped[list[dict]] = mapped_column(JSON, nullable=False)


class CommunicationRatingModel(Base):
    # How the executive spoke on a call, as an AI model judged it (see
    # app.domain.communication_rating). Keyed by call_id without a foreign
    # key, like post_call_summaries.
    __tablename__ = "communication_ratings"

    call_id: Mapped[str] = mapped_column(String, primary_key=True)
    overall: Mapped[str] = mapped_column(String, nullable=False)
    politeness: Mapped[str] = mapped_column(String, nullable=False)
    clarity: Mapped[str] = mapped_column(String, nullable=False)
    empathy: Mapped[str] = mapped_column(String, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str] = mapped_column(String, nullable=False, server_default="")
    rated_at: Mapped[float] = mapped_column(Float, nullable=False)
