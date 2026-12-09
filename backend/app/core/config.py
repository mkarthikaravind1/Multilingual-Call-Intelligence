import os
from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict
from pathlib import Path


def _env_file() -> Path | None:
    """The repository's .env, unless APP_ENV_FILE names another file, or is
    set empty to read none (the tests do, so they never use local secrets
    or services)."""
    override = os.environ.get("APP_ENV_FILE")
    if override is None:
        return Path(__file__).resolve().parents[3] / ".env"
    return Path(override) if override.strip() else None


ENV_FILE = _env_file()

class Settings(BaseSettings):
    app_env: str = "development"

    asr_provider: str = "not_configured"
    llm_provider: str = "not_configured"
    database_url: str = "not_configured"
    # The database owner, for migrations only (alembic); empty: DATABASE_URL.
    # The API itself connects as a role that cannot change tables (see
    # deploy/postgres/create-app-role.sh).
    migration_database_url: str = ""
    redis_url: str = "not_configured"

    groq_api_key: str = "not_configured"
    groq_model: str = "openai/gpt-oss-20b"
    # GPT-OSS models reason before answering, and the reasoning counts
    # towards Groq's token limits: "low" keeps it short (also avoids empty
    # replies). Empty: Groq's default. Ignored for other models.
    groq_reasoning_effort: str = "low"
    # How much an answer may vary from one request to the next (0 to 2). Low:
    # the same call gets the same complaints, tone and summary each time;
    # Groq's own default (1.0) let the same call's complaints change
    # between runs. None: Groq's default.
    groq_temperature: float | None = 0.2
    # Retries on rate limits (429) and server errors, waiting as long as
    # Groq asks ("try again in ...") between them.
    groq_max_retries: int = 4
    # The longest one request to Groq may take, each try. Without it the
    # library waits up to a minute per try, and every slow request holds a
    # worker thread that live calls need.
    groq_timeout_seconds: float = 20.0
    sarvam_api_key: str = "not_configured"
    sarvam_base_url: str = "https://api.sarvam.ai"
    sarvam_stt_model: str = "saaras:v3"
    # saaras:v3 output mode. "codemix" keeps English words in Latin script
    # inside Indic text (the default "transcribe" spells them in the native
    # script, which hides English keywords such as "brake" from the
    # estimator). Empty: don't send a mode (needed for models without one).
    sarvam_stt_mode: str | None = "codemix"
    sarvam_timeout_seconds: float = 30.0
    # A Sarvam request that hits a rate limit (429), a server error (5xx),
    # a dropped connection or a timeout is sent again this many times, after
    # SARVAM_RETRY_DELAY_SECONDS. Without it a live line is lost until the
    # after-call transcription. 0 turns retrying off.
    sarvam_retry_attempts: int = 1
    sarvam_retry_delay_seconds: float = 1.0
    # ASR_PROVIDER=local: our own speech server (speech-server/, running the
    # downloaded Indic-Transcribe model) instead of Sarvam's API. The Sarvam
    # settings above stay as they are, so switching back is one setting.
    # LOCAL_ASR_TOKEN must equal the server's SPEECH_SERVER_TOKEN.
    local_asr_url: str = "http://localhost:8090"
    local_asr_token: str = "not_configured"
    local_asr_timeout_seconds: float = 60.0
    # Sent again this many times when the server is busy, still loading its
    # model (503) or briefly unreachable, after LOCAL_ASR_RETRY_DELAY_SECONDS.
    local_asr_retry_attempts: int = 1
    local_asr_retry_delay_seconds: float = 1.0
    # Live audio: once ASR_LANGUAGE_LOCK_AFTER chunks in a row of a speaker
    # are heard in the same Indian language, the ASR is told that language
    # instead of guessing it from each few-second chunk. Released after
    # ASR_LANGUAGE_UNLOCK_AFTER empty or other-language chunks in a row.
    # 0 turns it off.
    asr_language_lock_after: int = 2
    asr_language_unlock_after: int = 2
    # How live speech is recognised. "chunked": the audio is cut where the
    # speaker pauses and each piece is sent off (works with any ASR
    # provider). "streaming" (Sarvam only): the audio goes to Sarvam as it
    # arrives over one open connection and each line comes back about half
    # a second after it was said; if that connection fails, the call
    # carries on with "chunked".
    live_asr_mode: str = "chunked"
    # Streaming: Sarvam ends a line after this many silent frames (32 ms
    # each at 16 kHz, 64 ms at 8 kHz); 8 is a quarter of a second.
    asr_streaming_pause_frames: int = 8
    # Streaming: a line still being spoken after this long is shown in parts.
    asr_streaming_max_segment_seconds: float = 8.0
    # After the call, transcribe its recorded audio again in windows of up
    # to POST_CALL_RETRANSCRIPTION_WINDOW_SECONDS (Sarvam's limit is 30 s),
    # in each speaker's language, and keep that transcript instead of the
    # live one (which was heard a few seconds at a time). About doubles the
    # ASR cost of a call. Recordings stay in memory (on the instance that
    # streamed the call) until then: at most CALL_RECORDING_MAX_CALLS calls,
    # each cut at CALL_RECORDING_MAX_SECONDS.
    post_call_retranscription_enabled: bool = False
    post_call_retranscription_window_seconds: float = 25.0
    post_call_retranscription_workers: int = 4
    call_recording_max_seconds: float = 3600.0
    call_recording_max_calls: int = 20
    # Keep each phone call's audio on disk, encrypted (see
    # app.services.recording_archive). Off unless turned on: recording
    # calls needs the customer's consent.
    recording_enabled: bool = False
    # Where the encrypted files go. With several API instances this must
    # be a folder they share.
    recording_dir: str = "data/recordings"
    # 32 random bytes in base64. Make one with:
    #   python -c "from app.services.recording_archive import generate_key; print(generate_key())"
    # Losing it makes every stored recording unreadable.
    recording_encryption_key: str = ""
    # A recording is removed this many days after its call.
    recording_retention_days: float = 90.0
    # Completed calls - transcript, customer and number, summaries, texts,
    # complaints and all else stored about them - are erased this many days
    # after they ended (see app.services.call_erasure). 0: kept for ever.
    # Choose it from what the business must keep and may keep (India's DPDP
    # Act: no longer than needed). Checked every LOG_RETENTION_SWEEP_SECONDS.
    call_retention_days: float = 0.0
    # How often expired recordings are removed (0: never).
    recording_retention_sweep_seconds: float = 3600.0
    # Copies off the server (see app.services.object_storage): each kept
    # recording, each finished call's transcript and the database backups.
    # "none": nothing is copied. "local": a folder (a stand-in for trying
    # it, or a network share). "s3": an S3-compatible bucket (Amazon S3,
    # Cloudflare R2, Backblaze B2, MinIO).
    archive_storage_provider: str = "none"
    archive_storage_local_dir: str = "data/archive"
    archive_s3_bucket: str = ""
    # Empty for Amazon S3; the service's address for the others.
    archive_s3_endpoint_url: str = ""
    archive_s3_region: str = ""
    # How the bucket is reached. "keys": the access key below.
    # "instance-role": the IAM role of the EC2 server the app runs on (the
    # key settings stay empty; ARCHIVE_S3_REGION is required).
    archive_s3_auth: str = "keys"
    archive_s3_access_key_id: str = ""
    archive_s3_secret_access_key: str = ""
    # A folder inside the bucket, when it is shared with something else.
    archive_key_prefix: str = ""
    # 32 random bytes in base64 (made like RECORDING_ENCRYPTION_KEY):
    # transcripts and backups are encrypted with it before they leave.
    # Losing it makes them unreadable.
    archive_encryption_key: str = ""
    # How often pending copies are made (0: never), how long after a call
    # ends its transcript is copied, and how many copies one sweep makes.
    archive_sweep_seconds: float = 300.0
    archive_transcript_delay_seconds: float = 900.0
    archive_batch_size: int = 50
    # Each stored recording is compared with its checksum this often; the
    # check looks for due recordings every INTEGRITY_SWEEP_SECONDS (0:
    # never), at most INTEGRITY_CHECK_BATCH_SIZE at a time.
    integrity_check_interval_seconds: float = 86400.0
    integrity_sweep_seconds: float = 3600.0
    integrity_check_batch_size: int = 500
    # Database backups into the same storage (needs pg_dump on the server).
    backup_enabled: bool = False
    backup_interval_seconds: float = 86400.0
    backup_retention_days: float = 14.0
    # How often a due backup is looked for (0: never).
    backup_sweep_seconds: float = 3600.0
    backup_pg_dump_path: str = "pg_dump"
    backup_timeout_seconds: float = 3600.0
    # The audit log (who did what, when) keeps an entry this many days.
    audit_log_retention_days: float = 365.0
    # The AI log keeps every request to the LLM for a call. "full": with the
    # prompt and the answer (they contain what the customer said);
    # "details": the task, model, time taken, outcome and token counts
    # only; "off": nothing.
    ai_log_mode: str = "full"
    # Short, because of what the prompts contain.
    ai_log_retention_days: float = 30.0
    # How often old entries of both logs are removed (0: never).
    log_retention_sweep_seconds: float = 3600.0
    sarvam_input_audio_codec: str | None = None
    # "sarvam" (its text-LID API) or "local" (from the line's script, no API).
    language_provider: str = "not_configured"
    diarization_enabled: bool = True
    diarization_provider: str = "not_configured"
    # Speaker roles (ICR / customer): "session" learns them per call (the
    # call's tracks when both sides are streamed separately, otherwise voice
    # tracking plus what each speaker says); "static" is for tests.
    role_provider: str = "session"
    # Also ask the LLM (LLM_PROVIDER) when the phrases leave roles unclear.
    role_llm_enabled: bool = False
    # Comma-separated phrases only the ICR says (the call-opening script,
    # e.g. "welcome to ABC Motors"); each one heard is strong evidence.
    role_icr_phrases: str = ""
    # Voice tracking on mixed audio: how alike (cosine, -1..1) a voice must
    # be to an earlier speaker's to be that speaker, and how many speakers
    # a call has at most.
    speaker_match_threshold: float = 0.45
    speaker_max_per_call: int = 2
    pyannote_model: str = "pyannote/speaker-diarization-community-1"
    # The commit of the model's Hugging Face repository to load, so a changed
    # upstream model is not picked up unreviewed. Unset: the commit this
    # project was tested with, for the default model (another model: its
    # latest). "latest": always the latest.
    pyannote_model_revision: str = ""
    huggingface_token: str = ""
    # CPU threads for diarization (torch). Torch defaults to every core, which
    # oversubscribes the CPU and can make pyannote 20x+ slower; 0 keeps that default.
    diarization_cpu_threads: int = 4
    summary_provider: str = "rule_based"
    # Which price-list services a call needs: "llm" (reads the whole call,
    # any supported language, understands "the battery is fine"; falls back
    # to the keywords when the LLM fails) or "rule_based" (English keywords).
    estimation_provider: str = "llm"
    # How long an API instance keeps the price list before re-reading it, so
    # a supervisor's save reaches every instance within this time.
    price_list_cache_seconds: float = 30.0
    # "rule_based", or "llm" (the rules plus an LLM detector that can only add).
    escalation_provider: str = "rule_based"
    # Emerging-complaint discovery: "rule_based" (same wording across calls)
    # or "llm" (groups differently worded complaints).
    emerging_complaint_provider: str = "rule_based"
    # Re-run discovery in the background whenever a call completes.
    emerging_complaint_auto_discovery: bool = True
    # How many of the most recent completed calls one discovery run reads.
    emerging_complaint_discovery_max_calls: int = 200
    # Background runs start at most this often (a burst of completed calls
    # waits and is covered by one run). Manual runs are not limited.
    emerging_complaint_discovery_min_interval_seconds: float = 300.0
    # Accepted themes become complaint categories; each API instance
    # re-reads them at most this often (seconds).
    complaint_category_cache_seconds: float = 30.0
    redis_key_prefix: str = "conversation_coverage"
    redis_ttl_seconds: float = 86400.0
    redis_socket_timeout_seconds: float = 5.0
    auth_secret_key: str = "not_configured"
    auth_access_token_expire_minutes: int = 30
    # A session can be refreshed for this long after signing in; then the
    # user signs in again.
    auth_session_max_hours: float = 12.0
    # Sign-in is refused for LOGIN_FAILURE_WINDOW_SECONDS after this many
    # failed attempts for one email from one address (only that address is
    # refused, so a stranger cannot lock the real user out), for one email
    # from any address, or from one address on any email.
    login_max_failures_per_email: int = 5
    login_max_failures_per_account: int = 30
    login_max_failures_per_address: int = 20
    login_failure_window_seconds: float = 900.0
    # An address the user signed in from stays known for this many days:
    # its failures do not count toward the account-wide limit, so guessing
    # from many addresses cannot lock the user out there. 0: no known
    # addresses.
    login_known_address_days: float = 30.0
    # Lines one person may type into calls per minute; 0: no limit. Speech
    # from phone calls is not counted.
    hand_lines_per_minute: int = 30
    # A line typed in by hand is analysed in the background, at most once
    # per LIVE_ANALYSIS_MIN_INTERVAL_SECONDS per call, as speech is; the
    # request answers with the analysis so far. false: each line is
    # analysed before the request answers (an LLM round per line).
    hand_lines_analysed_in_background: bool = True
    coverage_store_provider: str = "in_memory"

    telephony_provider: str = "plivo"
    plivo_auth_id: str = "not_configured"
    plivo_auth_token: str = "not_configured"
    plivo_validate_signatures: bool = True
    plivo_stream_base_url: str = "not_configured"
    plivo_public_base_url: str = ""
    plivo_stream_flush_seconds: float = 4.0
    # Live audio format asked of Plivo: "l16_16k" (16 kHz linear PCM, best
    # for transcription), "l16_8k" or "mulaw_8k" (phone quality).
    plivo_stream_audio: str = "l16_16k"
    # Live audio is sent for transcription when the speaker pauses: at least
    # PLIVO_STREAM_MIN_SPEECH_SECONDS of speech, then PLIVO_STREAM_PAUSE_SECONDS
    # quieter than PLIVO_STREAM_SILENCE_RMS (16-bit PCM level).
    # PLIVO_STREAM_FLUSH_SECONDS stays the upper limit; pause 0 = fixed chunks.
    plivo_stream_pause_seconds: float = 0.5
    # 2.5 s rather than shorter: a few seconds of speech is where the ASR
    # mishears words and the language most.
    plivo_stream_min_speech_seconds: float = 2.5
    plivo_stream_silence_rms: int = 350
    # Clean each track of live audio before speech-to-text and speaker
    # separation: a high-pass at AUDIO_HIGHPASS_HZ (hum, rumble) and light
    # spectral noise reduction, its noise learned from the quietest moments
    # of the call. Strength 0 to 1 (0: high-pass only). Adds 32 ms of delay
    # and a few ms of CPU per second of audio. The stored recording is
    # always the audio as it came in. Off: the audio goes on exactly as
    # before. On test recordings it lowered WER a little overall (13.5% to
    # 13.0% clean, 18.7% to 17.6% with noise at 5 dB) but made two noisy
    # real calls a little worse; see scripts/evaluate_noise_filter.py.
    audio_noise_filter_enabled: bool = True
    audio_noise_reduction_strength: float = 0.5
    audio_highpass_hz: float = 90.0
    # How each line sounds (pitch, loudness, speaking rate), against the
    # same speaker earlier in the call: a calm, raised or agitated voice,
    # kept on the line and shown beside the customer's lines.
    voice_tone_enabled: bool = True
    # Mixed audio (both speakers in one stream): a chunk in which the
    # speaker changes, each speaking at least this many seconds, is cut
    # there and each part transcribed on its own, so a line holds one
    # person's words and gets their role. Costs one more ASR request per
    # part. 0 (the default) turns it off: on the test recordings the speaker
    # model often named a short part's speaker wrongly, so cutting did not
    # yet make the roles better. Calls with a track per speaker (Plivo,
    # Asterisk) are not affected either way.
    live_split_min_turn_seconds: float = 0.0
    # Tell the tone analysis how the customer sounded ("[voice: raised]"
    # on the line), and let a clearly agitated voice move a neutral line
    # to negative (never further, never anything else).
    voice_tone_affects_sentiment: bool = True
    # Who an incoming call is connected to: comma-separated phone numbers
    # (E.164) and/or SIP endpoints (sip:icr@example.com), rung together.
    # When set, both sides are streamed as separate tracks: the caller
    # (inbound) is the customer and the dialled party (outbound) the ICR,
    # so speaker roles need no guessing. Empty: the caller is only streamed.
    plivo_icr_dial_targets: str = ""
    plivo_icr_caller_id: str = ""
    plivo_icr_dial_timeout_seconds: int = 30
    # TELEPHONY_PROVIDER=asterisk: calls reach the backend through the bridge
    # service (telephony-bridge/), which signs its requests with this secret.
    # The PLIVO_STREAM_* speech settings above apply to its audio as well.
    asterisk_bridge_secret: str = "not_configured"
    # The addresses the bridge reaches the backend on.
    asterisk_public_base_url: str = ""
    asterisk_stream_base_url: str = "not_configured"
    # Where the backend reaches the bridge, to place calls from the app and
    # to hang up and hold them. Empty: the app cannot act on phone calls.
    asterisk_bridge_control_url: str = ""
    # Who a call is connected to when no location's executives are known:
    # comma-separated phone numbers (E.164) and/or SIP addresses
    # (sip:1002@pbx.example.com), rung together.
    asterisk_icr_dial_targets: str = ""
    asterisk_icr_caller_id: str = ""
    asterisk_icr_dial_timeout_seconds: int = 30
    # Start new call (click-to-call): the numbers that may be rung start
    # with one of these, comma-separated (empty: any number), and how many
    # calls one executive may place in a day (0: no limit). A stolen
    # account must not ring premium or international numbers without end.
    click_to_call_allowed_prefixes: str = "+91"
    click_to_call_daily_limit: int = 100
    call_mapping_store_provider: str = "in_memory"
    call_mapping_key_prefix: str = "telephony_call_mapping"
    # CRM boundary: "none" (no CRM connected) or "json_file" (crm_json_path).
    crm_provider: str = "none"
    crm_json_path: str = ""
    # Prefixed to 10-digit national caller numbers so they match the CRM.
    phone_default_country_code: str = "91"
    customer_summary_enabled: bool = False
    customer_summary_delivery_provider: str = "disabled"
    customer_summary_default_channel: str = "sms"
    customer_summary_consent_required: bool = True
    customer_summary_sms_provider: str = "disabled"
    customer_summary_sms_sender_id: str = ""
    customer_summary_sms_timeout_seconds: float = 10.0
    customer_summary_sms_retry_attempts: int = 0
    # The longest SMS sent, in parts (153 Latin or 67 Tamil characters
    # each); a longer summary is replaced by the standard message. 0 = no limit.
    customer_summary_sms_max_parts: int = 3
    # A delivery that failed is tried again every RETRY_INTERVAL seconds
    # (0 disables the retries) until it was attempted MAX_ATTEMPTS times.
    customer_summary_retry_interval_seconds: float = 300.0
    customer_summary_max_attempts: int = 5
    customer_summary_whatsapp_provider: str = "disabled"
    customer_summary_whatsapp_sender_id: str = ""
    customer_summary_whatsapp_timeout_seconds: float = 10.0
    customer_summary_whatsapp_retry_attempts: int = 0
    # SMS Gateway for Android (customer_summary_delivery_provider=sms_gate).
    # Cloud relay by default; for the phone's local server use
    # http://<phone-ip>:8080/message.
    sms_gate_url: str = "https://api.sms-gate.app/3rdparty/v1/messages"
    sms_gate_username: str = ""
    sms_gate_password: str = ""
    sms_gate_sim_number: int | None = None
    sms_gate_ttl_seconds: int = 86400
    # MSG91 (customer_summary_delivery_provider=msg91): DLT-registered SMS.
    # Only approved templates are sent (app/messaging/dlt_templates.py);
    # each MSG91 template id below is linked to its DLT template id, the
    # entity id and the sender id (customer_summary_sms_sender_id) in the
    # MSG91 panel.
    msg91_auth_key: str = ""
    msg91_flow_url: str = "https://control.msg91.com/api/v5/flow"
    msg91_dlt_entity_id: str = ""
    msg91_template_id_full: str = ""
    msg91_template_id_concern: str = ""
    msg91_template_id_general: str = ""
    # The company name written into the approved template wording.
    sms_brand_name: str = ""

    # --- Production readiness ---
    # Comma-separated browser origins allowed to call the API.
    cors_allowed_origins: str = "http://localhost:5173"
    # Logging: "text" for people, "json" for log collectors.
    log_level: str = "INFO"
    log_format: str = "text"
    # When set, GET /metrics requires "Authorization: Bearer <token>".
    metrics_token: str = ""
    # Where live state shared between API instances lives (open media
    # streams, speaker roles, job locks): "in_memory" (one instance) or "redis".
    live_state_store_provider: str = "in_memory"
    live_state_key_prefix: str = "live_state"
    # How long an active call's live analysis (sentiment, next question,
    # estimate) is kept without new speech.
    live_analysis_ttl_seconds: float = 14400.0
    # A call's live AI analysis (complaints, sentiment, next question,
    # escalation, estimate) starts at most this often; speech in between is
    # covered by the next run. Each run makes several LLM calls. 0 = no limit.
    live_analysis_min_interval_seconds: float = 30.0
    # "standard": as above. "fast": no waiting, so the analysis follows
    # every customer line (one run at a time per call; lines spoken while
    # it runs share the next run). Several times the LLM requests and
    # tokens per call: for a paid LLM key, not a free tier.
    live_analysis_speed: str = "standard"
    # How many calls' live analyses run at the same time; the others wait
    # their turn. Each is a few LLM requests (seconds), so about one worker
    # per 10 calls in progress at the standard speed, more with "fast".
    # Bounded by the LLM provider's rate limit rather than by this machine.
    live_analysis_workers: int = 16
    # Threads for live audio transcription and post-call AI work, apart
    # from the ones that serve pages (see app.services.provider_pool). They
    # mostly wait on the providers: about one per track of a call in
    # progress is plenty.
    provider_workers: int = 64
    # The supervisor's Ongoing Calls page. Its view of the calls in progress
    # is read at most this often and shared by everyone who has it open.
    live_calls_cache_seconds: float = 2.0
    # How often the alerts of the calls in progress are brought up to date
    # in the background (an alert can be this late on screen). 0: never;
    # alerts then change only when a call is analysed.
    live_alert_sweep_seconds: float = 10.0
    # On-screen alerts on live calls (see app.services.call_alerts).
    # A complaint not asked about this long after it was detected.
    alert_uncovered_after_seconds: float = 60.0
    # Categories that always alert, comma-separated (any category with
    # "safety" in its name does too).
    alert_high_severity_categories: str = "Hygiene"
    # A complaint detected with less confidence than this (0 to 1).
    alert_low_confidence_below: float = 0.6
    # A negative, frustrated or escalating tone alerts when the analysis
    # is at least this sure of it.
    alert_negative_sentiment_min_confidence: float = 0.6
    # Poor audio: this many of the last 6 stretches of speech could not be
    # transcribed, or the last lines' average transcription confidence
    # (when the recogniser gives one) is below the second value.
    alert_poor_audio_unrecognised_chunks: int = 3
    alert_poor_audio_confidence_below: float = 0.6
    # Poor audio, too, when the speech of the last stretches is less than
    # this many dB above the background noise (median); 0 turns it off.
    # Measured whether or not AUDIO_NOISE_FILTER_ENABLED is on.
    alert_poor_audio_snr_below_db: float = 8.0
    # "combined": during a call, complaints, sentiment and escalation come
    # from one LLM request (each part asked separately if its answer is
    # unusable); "separate": three requests. The final analysis after the
    # call always uses separate requests.
    live_analysis_mode: str = "combined"
    # How many questions are suggested at a time, the most relevant first.
    question_suggestion_limit: int = 3
    # With LIVE_ANALYSIS_MODE=combined: have that one request write the
    # suggested questions too, instead of a request of their own after it.
    # They then appear with the analysis (the SRD asks for 1.5 s), and the
    # check below takes out any already answered a moment later.
    live_questions_in_analysis: bool = True
    # Check the suggested questions against what the customer already said
    # (one extra short LLM request for all of them); those asking for it
    # are dropped.
    question_answered_check: bool = True
    # The model for that check (empty: GROQ_MODEL). On the test calls
    # gpt-oss-120b judged 12/12 checks right where gpt-oss-20b missed some.
    question_check_model: str = "openai/gpt-oss-120b"
    # Browser live-call WebSockets authenticate with a single-use ticket
    # (POST /api/v1/calls/{call_id}/live-token), never the access token.
    live_call_ws_token_ttl_seconds: int = 60
    # How often an open live-call WebSocket checks for new analysis to push.
    live_call_push_interval_seconds: float = 0.5
    # Telephony media streams must present a signed per-call token.
    telephony_stream_auth_required: bool = True
    telephony_stream_token_ttl_seconds: int = 3600
    # Learning loop: corrections are proposed to a reviewer as an
    # improvement once at least MIN_CORRECTIONS of them match, from at
    # least MIN_CALLS different calls, and they make up at least
    # MIN_CORRECTION_RATE of the calls on which the AI gave that output.
    learning_pattern_min_corrections: int = 3
    learning_pattern_min_calls: int = 2
    learning_pattern_min_correction_rate: float = 0.3
    # Communication rating: an AI model grades how the executive spoke on
    # each completed call (politeness, clarity, empathy). A background job
    # rates the unrated calls, older ones included, BATCH at a time every
    # INTERVAL seconds, never while a call is in progress. 0 disables it
    # (`python -m app.cli rate-calls` still works).
    communication_rating_interval_seconds: float = 300.0
    communication_rating_batch_size: int = 3
    # Post-call repair: retries completed calls whose summary was never
    # produced. 0 disables the background sweep (manual retry still works).
    post_call_repair_interval_seconds: float = 300.0
    # A call must stay unprocessed this long before the sweep retries it, so
    # it never races the normal post-call processing.
    post_call_repair_min_age_seconds: float = 120.0
    post_call_repair_max_attempts: int = 5
    post_call_repair_scan_limit: int = 500
    # A call stopped by the LLM's rate limit does not use up an attempt:
    # it is tried again when the LLM said the limit clears, at the latest
    # RETRY seconds later, and given up on after GIVE_UP seconds.
    post_call_repair_rate_limit_retry_seconds: float = 3600.0
    post_call_repair_rate_limit_give_up_seconds: float = 86400.0
    # Stale calls: a phone call whose hangup was never reported is
    # completed once its stream is closed and nothing was said for
    # STALE_CALL_IDLE_SECONDS. Interval 0 disables the sweep.
    stale_call_sweep_interval_seconds: float = 120.0
    stale_call_idle_seconds: float = 600.0
    # Creates this admin at startup when no user exists yet.
    bootstrap_admin_email: str = ""
    bootstrap_admin_password: str = ""

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        case_sensitive=False,
    )

    @property
    def is_production(self) -> bool:
        return self.app_env.strip().lower() == "production"

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.cors_allowed_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()

settings = get_settings()