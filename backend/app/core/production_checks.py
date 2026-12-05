"""Configuration mistakes that are harmless on a laptop but unsafe in
production. With APP_ENV=production the app refuses to start on any of
them; elsewhere they are logged as warnings."""

from pathlib import Path

from app.core.config import Settings
from app.services.ai_log import AiLogMode

_UNSET = {"", "not_configured", "change-me-in-development"}
MIN_SECRET_LENGTH = 32
# Prefix of every placeholder in deploy/.env.production.example.
PLACEHOLDER_PREFIX = "replace-with-"


class UnsafeConfigurationError(RuntimeError):
    pass


def _s3_problems(settings: Settings) -> list[str]:
    """An S3 bucket that could not be reached the way ARCHIVE_S3_AUTH says."""
    from app.services.object_storage import S3_AUTH_INSTANCE_ROLE, S3_AUTH_MODES, s3_auth_mode

    mode = s3_auth_mode(settings)
    if mode not in S3_AUTH_MODES:
        return ["ARCHIVE_S3_AUTH must be keys or instance-role."]

    def unset(value: str) -> bool:
        return not value.strip() or value.startswith(PLACEHOLDER_PREFIX)

    if mode == S3_AUTH_INSTANCE_ROLE:
        problems = [
            f"{name} must be set for S3 storage with ARCHIVE_S3_AUTH=instance-role."
            for name, value in (
                ("ARCHIVE_S3_BUCKET", settings.archive_s3_bucket),
                ("ARCHIVE_S3_REGION", settings.archive_s3_region),
            )
            if unset(value)
        ]
        # A key left in place would win over the role in some tools and not
        # others; with a role there must be no key at all.
        problems += [
            f"{name} must be empty with ARCHIVE_S3_AUTH=instance-role."
            for name, value in (
                ("ARCHIVE_S3_ACCESS_KEY_ID", settings.archive_s3_access_key_id),
                ("ARCHIVE_S3_SECRET_ACCESS_KEY", settings.archive_s3_secret_access_key),
            )
            if value.strip()
        ]
        return problems
    return [
        f"{name} must be set for S3 storage."
        for name, value in (
            ("ARCHIVE_S3_BUCKET", settings.archive_s3_bucket),
            ("ARCHIVE_S3_ACCESS_KEY_ID", settings.archive_s3_access_key_id),
            ("ARCHIVE_S3_SECRET_ACCESS_KEY", settings.archive_s3_secret_access_key),
        )
        if unset(value)
    ]


def _data_safety_problems(settings: Settings) -> list[str]:
    """Copies off the server and backups that are asked for but could not
    run, or would send something unencrypted."""
    # Imported here: the recording module pulls in the cryptography library.
    from app.services.recording_archive import RecordingError, parse_key

    problems: list[str] = []
    provider = settings.archive_storage_provider.strip().lower()
    if provider not in {"", "none", "local", "s3"}:
        return ["ARCHIVE_STORAGE_PROVIDER must be none, local or s3."]
    if provider in {"", "none"}:
        if settings.backup_enabled:
            problems.append(
                "BACKUP_ENABLED is true but ARCHIVE_STORAGE_PROVIDER does not say where "
                "backups go."
            )
        return problems
    try:
        parse_key(settings.archive_encryption_key, "ARCHIVE_ENCRYPTION_KEY")
    except RecordingError as error:
        problems.append(f"ARCHIVE_STORAGE_PROVIDER is {provider} but {error}")
    if provider == "local" and not settings.archive_storage_local_dir.strip():
        problems.append("ARCHIVE_STORAGE_LOCAL_DIR is not set.")
    if provider == "s3":
        problems.extend(_s3_problems(settings))
    if settings.backup_enabled and settings.backup_retention_days <= 0:
        problems.append("BACKUP_RETENTION_DAYS must be more than 0.")
    return problems


def _msg91_problems(settings: Settings) -> list[str]:
    """MSG91 sends only DLT-approved templates; every id they need must be set."""
    problems = [
        f"{name} is required to send customer summaries through MSG91."
        for name, value in (
            ("MSG91_AUTH_KEY", settings.msg91_auth_key),
            ("MSG91_DLT_ENTITY_ID", settings.msg91_dlt_entity_id),
            ("MSG91_TEMPLATE_ID_FULL", settings.msg91_template_id_full),
            ("MSG91_TEMPLATE_ID_CONCERN", settings.msg91_template_id_concern),
            ("MSG91_TEMPLATE_ID_GENERAL", settings.msg91_template_id_general),
            ("SMS_BRAND_NAME", settings.sms_brand_name),
        )
        if value.strip() in _UNSET or value.startswith(PLACEHOLDER_PREFIX)
    ]
    sender_id = settings.customer_summary_sms_sender_id.strip()
    if not (len(sender_id) == 6 and sender_id.isascii() and sender_id.isalpha()):
        problems.append(
            "CUSTOMER_SUMMARY_SMS_SENDER_ID must be the 6-letter DLT header to send "
            "customer summaries through MSG91."
        )
    return problems


def _asterisk_problems(settings: Settings) -> list[str]:
    problems: list[str] = []
    secret = settings.asterisk_bridge_secret.strip()
    if (
        secret in _UNSET
        or secret.startswith(PLACEHOLDER_PREFIX)
        or len(secret) < MIN_SECRET_LENGTH
    ):
        problems.append(
            f"ASTERISK_BRIDGE_SECRET must be a random value of at least {MIN_SECRET_LENGTH} "
            "characters."
        )
    if not settings.telephony_stream_auth_required:
        problems.append("TELEPHONY_STREAM_AUTH_REQUIRED must be true when telephony is enabled.")
    if not settings.asterisk_stream_base_url.strip().startswith("wss://"):
        problems.append("ASTERISK_STREAM_BASE_URL must be a wss:// URL.")
    if not settings.asterisk_public_base_url.strip().startswith("https://"):
        problems.append(
            "ASTERISK_PUBLIC_BASE_URL must be the https:// address the bridge reaches."
        )
    if not settings.asterisk_icr_dial_targets.strip():
        problems.append(
            "ASTERISK_ICR_DIAL_TARGETS is empty: incoming calls would not be connected to an ICR."
        )
    return problems


def _plivo_problems(settings: Settings) -> list[str]:
    if settings.plivo_auth_token.strip() in _UNSET:
        return []  # telephony is off
    problems: list[str] = []
    if not settings.plivo_validate_signatures:
        problems.append("PLIVO_VALIDATE_SIGNATURES must be true when telephony is enabled.")
    if not settings.telephony_stream_auth_required:
        problems.append("TELEPHONY_STREAM_AUTH_REQUIRED must be true when telephony is enabled.")
    if not settings.plivo_stream_base_url.strip().startswith("wss://"):
        problems.append("PLIVO_STREAM_BASE_URL must be a wss:// URL.")
    if not settings.plivo_public_base_url.strip().startswith("https://"):
        problems.append(
            "PLIVO_PUBLIC_BASE_URL must be the https:// address Plivo's webhooks reach."
        )
    if not settings.plivo_icr_dial_targets.strip():
        problems.append(
            "PLIVO_ICR_DIAL_TARGETS is empty: incoming calls would not be connected to an ICR."
        )
    return problems


def _telephony_problems(settings: Settings) -> list[str]:
    if settings.telephony_provider.strip().lower() == "asterisk":
        return _asterisk_problems(settings)
    return _plivo_problems(settings)


def auth_secret_problem(settings: Settings) -> str | None:
    secret = settings.auth_secret_key.strip()
    if (
        secret in _UNSET
        or len(secret) < MIN_SECRET_LENGTH
        or secret.lower().startswith(PLACEHOLDER_PREFIX)
    ):
        return f"AUTH_SECRET_KEY must be a random value of at least {MIN_SECRET_LENGTH} characters."
    return None


def configuration_problems(settings: Settings) -> list[str]:
    problems: list[str] = []

    secret_problem = auth_secret_problem(settings)
    if secret_problem:
        problems.append(secret_problem)
    if settings.database_url.strip() in _UNSET:
        problems.append("DATABASE_URL is not configured.")

    origins = settings.cors_origins
    if not origins:
        problems.append("CORS_ALLOWED_ORIGINS is empty; the web app could not call the API.")
    if "*" in origins:
        problems.append("CORS_ALLOWED_ORIGINS must list origins explicitly, not '*'.")
    plain_http = [o for o in origins if o != "*" and not o.startswith("https://")]
    if plain_http:
        problems.append(
            "CORS_ALLOWED_ORIGINS must be https:// origins (the address behind caddy): "
            + ", ".join(plain_http)
        )

    metrics_token = settings.metrics_token.strip()
    if (
        not metrics_token
        or metrics_token.startswith(PLACEHOLDER_PREFIX)
        or len(metrics_token) < MIN_SECRET_LENGTH
    ):
        problems.append(
            f"METRICS_TOKEN must be a random value of at least {MIN_SECRET_LENGTH} characters: "
            "without it /metrics is open to anyone who can reach the API."
        )

    problems.extend(_telephony_problems(settings))

    if settings.crm_provider.strip().lower() == "json_file":
        crm_path = settings.crm_json_path.strip()
        if not crm_path or not Path(crm_path).is_file():
            problems.append(
                "CRM_JSON_PATH must point at the customer file when CRM_PROVIDER is json_file."
            )

    if settings.customer_summary_enabled:
        delivery = settings.customer_summary_delivery_provider.strip().lower()
        if delivery in {"disabled", "none", "null", "noop"}:
            problems.append(
                "CUSTOMER_SUMMARY_ENABLED is true but CUSTOMER_SUMMARY_DELIVERY_PROVIDER "
                f"is {delivery!r}: no customer would receive a summary."
            )
        elif delivery == "sms_gate" and (
            settings.sms_gate_username.strip() in _UNSET
            or settings.sms_gate_password.strip() in _UNSET
        ):
            problems.append(
                "SMS_GATE_USERNAME and SMS_GATE_PASSWORD are required to send customer "
                "summaries through the SMS gateway."
            )
        elif delivery == "msg91":
            problems.extend(_msg91_problems(settings))

    if settings.recording_enabled:
        # Imported here: only this check needs the encryption library.
        from app.services.recording_archive import RecordingError, parse_key

        try:
            parse_key(settings.recording_encryption_key)
        except RecordingError as error:
            problems.append(f"RECORDING_ENABLED is true but {error}")
        if settings.recording_retention_days <= 0:
            problems.append("RECORDING_RETENTION_DAYS must be more than 0.")

    problems.extend(_data_safety_problems(settings))

    if settings.audit_log_retention_days <= 0:
        problems.append("AUDIT_LOG_RETENTION_DAYS must be more than 0.")
    ai_log_mode = settings.ai_log_mode.strip().lower()
    if ai_log_mode not in {mode.value for mode in AiLogMode}:
        problems.append("AI_LOG_MODE must be full, details or off.")
    elif ai_log_mode != AiLogMode.OFF.value and settings.ai_log_retention_days <= 0:
        problems.append("AI_LOG_RETENTION_DAYS must be more than 0.")

    if settings.role_provider.strip().lower() != "session":
        problems.append("ROLE_PROVIDER must be session (static is for tests).")

    shared = settings.live_state_store_provider.strip().lower() == "redis"
    if shared and settings.call_mapping_store_provider.strip().lower() != "redis":
        problems.append(
            "CALL_MAPPING_STORE_PROVIDER must be redis when LIVE_STATE_STORE_PROVIDER is redis "
            "(several instances must share the telephony call mapping)."
        )

    placeholders = sorted(
        name.upper()
        for name, value in settings.model_dump().items()
        if isinstance(value, str) and value.strip().lower().startswith(PLACEHOLDER_PREFIX)
    )
    if placeholders:
        problems.append(
            "These settings still hold example placeholders: " + ", ".join(placeholders) + "."
        )

    if settings.bootstrap_admin_password and len(settings.bootstrap_admin_password) < 12:
        problems.append("BOOTSTRAP_ADMIN_PASSWORD must be at least 12 characters.")

    if not settings.call_retention_days or settings.call_retention_days <= 0:
        problems.append(
            "CALL_RETENTION_DAYS must say how many days a finished call is kept "
            "(0 keeps customers' calls for ever)."
        )

    return problems


def check_configuration(settings: Settings, logger) -> None:
    # Whoever knows the sign-in secret can make an admin token, so no copy
    # starts without a real one, whatever APP_ENV says.
    secret_problem = auth_secret_problem(settings)
    if secret_problem:
        raise UnsafeConfigurationError(
            "Refusing to start: " + secret_problem
            + " Generate one with: python -c \"import secrets; print(secrets.token_urlsafe(48))\""
        )
    problems = configuration_problems(settings)
    if not problems:
        return
    if settings.is_production:
        raise UnsafeConfigurationError(
            "Refusing to start with an unsafe production configuration:\n- "
            + "\n- ".join(problems)
        )
    for problem in problems:
        logger.warning("Configuration: %s", problem)
