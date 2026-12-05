import io
import logging
import string
import time
import wave
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import Protocol
from uuid import uuid4

from app.ai.asr.provider import (
    ASRProvider,
    ASRResult,
    NoSpeechDetected,
    TimedText,
    transcribe_in_supported_language,
)
from app.ai.language.provider import (
    LanguageIdentificationProvider,
    LanguageIdentificationResult,
    LanguageSpan,
)
from app.ai.speaker.provider import (
    DiarizationError,
    DiarizationProvider,
    DiarizedSegment,
    RoleIdentificationProvider,
    SpeakerRole as AISpeakerRole,
    SpeakerRoleAssignment,
)
from app.audio.voice_tone import VoiceBaselines, VoiceFeatures, measure_wav
from app.domain.conversation import UtteranceNotLatestError
from app.core.languages import INDIC_LANGUAGES
from app.domain.utterance import SpeakerRole, Utterance
from app.observability.metrics import (
    LIVE_CHUNK_SPLITS,
    PROVIDER_ERRORS,
    PROVIDER_REQUEST_DURATION,
    VOICE_TONES,
)
from app.services.call_workflow_service import CallAnalysisResult
from app.services.language_lock import LanguageLock
from app.services.speaker_alignment import align_timed_text_to_speakers

logger = logging.getLogger(__name__)

_AI_TO_DOMAIN_ROLE: dict[AISpeakerRole, SpeakerRole] = {
    AISpeakerRole.ICR: SpeakerRole.ICR,
    AISpeakerRole.CUSTOMER: SpeakerRole.CUSTOMER,
    AISpeakerRole.UNKNOWN: SpeakerRole.UNKNOWN,
}
_DOMAIN_TO_AI_ROLE: dict[SpeakerRole, AISpeakerRole] = {
    domain: ai for ai, domain in _AI_TO_DOMAIN_ROLE.items()
}


class AudioPipelineError(Exception):
    pass


class EmptyTranscriptError(AudioPipelineError, NoSpeechDetected):
    """The audio held no speech."""

class UtteranceProcessor(Protocol):
    def process_utterance(
        self, call_id: str, utterance: Utterance
    ) -> CallAnalysisResult: ...

    def process_utterance_update(
        self, call_id: str, utterance: Utterance
    ) -> CallAnalysisResult: ...

class AudioProcessingPipeline:
    def __init__(
        self,
        asr_provider: ASRProvider,
        language_provider: LanguageIdentificationProvider,
        diarization_provider: DiarizationProvider,
        role_provider: RoleIdentificationProvider,
        workflow_service: UtteranceProcessor,
        id_factory: Callable[[], str] = lambda: str(uuid4()),
        language_lock: LanguageLock | None = None,
        voice_tone: bool = False,
        split_min_turn_seconds: float = 0.0,
    ) -> None:
        self._asr_provider = asr_provider
        # Mixed audio: a chunk in which the speaker changes, each side
        # speaking at least this long, is transcribed in parts, one per
        # speaker, so a line holds one person's words. 0: never split.
        self._split_min_turn_seconds = split_min_turn_seconds
        # Live audio: tells the ASR each speaker's language once it is
        # known (only for ASR providers that take a language hint).
        self._language_lock = (
            language_lock if getattr(asr_provider, "supports_language_hint", False) else None
        )
        self._language_provider = language_provider
        self._diarization_provider = diarization_provider
        self._role_provider = role_provider
        self._workflow_service = workflow_service
        self._id_factory = id_factory
        # Live audio: per track (None: a mixed stream), the utterance the
        # next chunk of that track may continue, if any.
        self._open_utterances: dict[str | None, Utterance] = {}
        # Live audio: where the latest utterance this pipeline added starts.
        self._latest_start: float | None = None
        # Live audio, VOICE_TONE_ENABLED: each speaker's usual voice in the
        # call, and per track how the open utterance has sounded so far.
        self._voices = VoiceBaselines() if voice_tone else None
        self._open_voices: dict[str | None, VoiceFeatures | None] = {}
        # Mixed audio: where in the chunk the latest line's speaker spoke
        # (from diarization), so only their voice is measured.
        self._speaker_spans: list[tuple[float, float]] | None = None

    def process_audio(
        self,
        call_id: str,
        audio: bytes,
        start_offset: float = 0.0,
        *,
        continues_previous: bool = False,
        ends_utterance: bool = True,
        track: str | None = None,
        speaker_role: SpeakerRole | None = None,
        transcribed: ASRResult | None = None,
    ) -> CallAnalysisResult:
        """Transcribe one chunk of audio into the call.

        Live audio arrives in chunks cut at a time limit, so one sentence can
        span several chunks. A chunk whose speech continues the previous
        chunk's (continues_previous) extends the open utterance in place,
        keeping its utterance_id, so the transcript grows instead of
        splitting; ends_utterance (a pause, or the end of the stream) closes
        it. The defaults keep every chunk a separate utterance.

        A call whose two sides arrive as separate tracks passes each chunk's
        track and the speaker_role it belongs to: no diarization is needed
        then, and each track keeps its own open utterance.

        transcribed is the chunk's text when the streaming recogniser has
        already heard it: the audio is then not sent for transcription again
        (it is still what tells the speakers of a mixed stream apart), and
        the language that recogniser named is taken as it is.

        A chunk of a mixed stream in which the speaker changes is first cut
        where they change (see split_min_turn_seconds); each part is then
        added as a chunk of its own.
        """
        diarization = None
        if (
            self._split_min_turn_seconds > 0
            and track is None
            and speaker_role is None
            and transcribed is None
        ):
            self._validate_input(audio, start_offset)
            try:
                diarization = self._diarize(audio)
            except (AudioPipelineError, DiarizationError):
                diarization = None  # tried again, as before, for the role
            parts = None if diarization is None else self._speaker_parts(audio, *diarization)
            if parts is not None:
                return self._process_parts(
                    call_id, parts, start_offset, continues_previous, ends_utterance
                )
        return self._process_chunk(
            call_id,
            audio,
            start_offset,
            continues_previous=continues_previous,
            ends_utterance=ends_utterance,
            track=track,
            speaker_role=speaker_role,
            transcribed=transcribed,
            # Already diarized: the chunk's speaker comes from the same answer.
            diarization=diarization,
        )

    def _process_parts(
        self,
        call_id: str,
        parts: list["_SpeakerPart"],
        start_offset: float,
        continues_previous: bool,
        ends_utterance: bool,
    ) -> CallAnalysisResult:
        """Each speaker's part of a chunk as a line of its own: only the
        first may carry on the line before it, only the last stays open."""
        result: CallAnalysisResult | None = None
        heard = False
        for index, part in enumerate(parts):
            first, last = index == 0, index == len(parts) - 1
            try:
                result = self._process_chunk(
                    call_id,
                    part.audio,
                    start_offset + part.start,
                    continues_previous=continues_previous and first,
                    ends_utterance=ends_utterance if last else True,
                    diarization=(part.segments, part.roles),
                )
                heard = True
            except NoSpeechDetected:
                # A short part may hold no words the ASR can make out; the
                # other speaker's part still counts.
                continue
        if not heard:
            raise EmptyTranscriptError("No speech in any speaker's part of the chunk.")
        return result  # type: ignore[return-value]

    def _speaker_parts(
        self,
        audio: bytes,
        segments: list[DiarizedSegment],
        roles: dict[str, AISpeakerRole],
    ) -> list["_SpeakerPart"] | None:
        """The chunk cut where its speaker changes, or None to keep it
        whole (one speaker, or no turn long enough)."""
        runs = speaker_runs(segments, self._split_min_turn_seconds)
        if len(runs) < 2:
            return None
        try:
            pcm, rate, params = _read_wav(audio)
        except (wave.Error, EOFError):
            return None
        total = len(pcm) / (params.sampwidth * params.nchannels) / rate
        cuts = [0.0, *(cut for _, _, cut in runs[:-1]), total]
        parts = []
        for start, end in zip(cuts, cuts[1:]):
            if end - start <= 0:
                continue
            parts.append(
                _SpeakerPart(
                    start=start,
                    audio=_wav_slice(pcm, rate, params, start, end),
                    segments=[
                        replace(
                            s,
                            start_time=max(s.start_time, start) - start,
                            end_time=min(s.end_time, end) - start,
                        )
                        for s in segments
                        if min(s.end_time, end) > max(s.start_time, start)
                    ],
                    roles=roles,
                )
            )
        if len(parts) < 2:
            return None
        LIVE_CHUNK_SPLITS.inc(str(len(parts)))
        logger.info(
            "Speaker changes in a %.1fs chunk; transcribing it in %d parts", total, len(parts)
        )
        return parts

    def _process_chunk(
        self,
        call_id: str,
        audio: bytes,
        start_offset: float,
        *,
        continues_previous: bool,
        ends_utterance: bool,
        track: str | None = None,
        speaker_role: SpeakerRole | None = None,
        transcribed: ASRResult | None = None,
        diarization: tuple[list[DiarizedSegment], dict[str, AISpeakerRole]] | None = None,
    ) -> CallAnalysisResult:
        # Taken up front: if this chunk fails, the next one starts afresh.
        open_utterance = self._open_utterances.pop(track, None)
        open_voice = self._open_voices.pop(track, None)
        self._speaker_spans = None
        utterance = self._build_live_utterance(
            audio, start_offset, track, speaker_role, transcribed, diarization
        )
        voice = self._measure_voice(audio, utterance, start_offset)

        if continues_previous and open_utterance is not None and _can_continue(
            open_utterance, utterance
        ):
            extended = _continue_utterance(open_utterance, utterance)
            extended_voice = _combined(open_voice, voice)
            extended = self._with_voice(extended, track, extended_voice)
            try:
                result = self._workflow_service.process_utterance_update(
                    call_id, extended
                )
            except UtteranceNotLatestError:
                # Another utterance was added in between; start a new one.
                logger.info(
                    "Utterance %r is no longer the latest of call %r; starting a new one.",
                    open_utterance.utterance_id,
                    call_id,
                )
            else:
                self._settle_voice(extended, track, extended_voice, ends_utterance)
                if not ends_utterance:
                    self._open_utterances[track] = extended
                return result

        utterance = self._with_voice(utterance, track, voice)
        utterance = self._in_call_order(utterance)
        result = self._workflow_service.process_utterance(call_id, utterance)
        self._latest_start = utterance.start_time
        self._settle_voice(utterance, track, voice, ends_utterance)
        if not ends_utterance:
            self._open_utterances[track] = utterance
        self._name_earlier_speakers(call_id)
        return result

    # --- How the line sounded (VOICE_TONE_ENABLED) ---

    def _measure_voice(
        self, audio: bytes, utterance: Utterance, start_offset: float
    ) -> VoiceFeatures | None:
        """The voice of the line's speaker in this chunk: within the line's
        times, and on mixed audio only where diarization heard them. Never
        fails the chunk."""
        if self._voices is None:
            return None
        start = utterance.start_time - start_offset
        end = utterance.end_time - start_offset
        spans = [(start, end)] if end > start else None
        if self._speaker_spans is not None:
            spans = [
                (max(s, start), min(e, end)) if spans else (s, e)
                for s, e in self._speaker_spans
            ]
        try:
            with _measured("voice_tone"):
                return measure_wav(
                    audio,
                    words=len(utterance.transcript.split()),
                    duration=utterance.duration,
                    spans=spans,
                )
        except Exception:
            logger.exception("Could not measure the voice of a line")
            return None

    def _voice_key(self, utterance: Utterance, track: str | None) -> str:
        # A track is one speaker; on mixed audio, the speaker's role.
        return f"track:{track}" if track is not None else utterance.speaker_role.value

    def _with_voice(
        self, utterance: Utterance, track: str | None, voice: VoiceFeatures | None
    ) -> Utterance:
        if self._voices is None or voice is None:
            return utterance
        tone = self._voices.judge(self._voice_key(utterance, track), voice)
        VOICE_TONES.inc(tone.cue.value if tone.cue is not None else "none")
        return replace(utterance, voice_tone=tone)

    def _settle_voice(
        self,
        utterance: Utterance,
        track: str | None,
        voice: VoiceFeatures | None,
        ends_utterance: bool,
    ) -> None:
        """A finished line joins its speaker's usual voice; an open one
        keeps its voice so far for the chunk that carries it on."""
        if self._voices is None:
            return
        if not ends_utterance:
            self._open_voices[track] = voice
        elif voice is not None:
            self._voices.add(self._voice_key(utterance, track), voice)

    def _name_earlier_speakers(self, call_id: str) -> bool:
        """Once the speakers are told apart, the lines stored before that
        get their speaker. True when a line changed. Never fails the chunk
        that brought the news."""
        try:
            settled = self._role_provider.take_settled_lines()
            roles = {
                said: _AI_TO_DOMAIN_ROLE[role]
                for said, role in settled
                if _AI_TO_DOMAIN_ROLE.get(role) not in (None, SpeakerRole.UNKNOWN)
            }
            name_speakers = getattr(self._workflow_service, "name_speakers", None)
            if not roles or name_speakers is None:
                return False
            changed = name_speakers(call_id, roles)
        except Exception:
            logger.exception("Could not name the earlier speakers of call %r", call_id)
            return False
        # A line still open keeps its new speaker when it grows.
        for track, open_utterance in list(self._open_utterances.items()):
            role = next(
                (r for said, r in roles.items() if _continues(open_utterance.transcript, said)),
                None,
            )
            if open_utterance.speaker_role == SpeakerRole.UNKNOWN and role is not None:
                self._open_utterances[track] = replace(open_utterance, speaker_role=role)
        return bool(changed)

    def _build_live_utterance(
        self,
        audio: bytes,
        start_offset: float,
        track: str | None,
        speaker_role: SpeakerRole | None,
        transcribed: ASRResult | None = None,
        diarization: tuple[list[DiarizedSegment], dict[str, AISpeakerRole]] | None = None,
    ) -> Utterance:
        self._validate_input(audio, start_offset)
        asr_result = transcribed or self._transcribe_live(audio, track)
        # The streaming recogniser names the language with the text; asking
        # the language provider as well would hold every line back.
        known = None if transcribed is None else (transcribed.detected_language,)
        if speaker_role is None:
            segments, role_map = diarization if diarization is not None else (None, None)
            utterance = self._build_single_utterance(
                audio,
                asr_result,
                start_offset,
                diarization_segments=segments,
                role_map=role_map,
                learn_roles=True,
                languages=known,
            )
        else:
            languages = known or self._identify_languages(asr_result)
            if track is not None:
                # Keeps the call's speaker session in step with its tracks.
                self._observe_speech(track, asr_result.transcript, speaker_role)
            utterance = self._create_utterance(
                asr_result, speaker_role, languages, start_offset
            )
        if self._language_lock is not None:
            self._language_lock.observe(
                track, _heard_language(utterance.languages, asr_result.detected_language)
            )
        return utterance

    def _transcribe_live(self, audio: bytes, track: str | None) -> ASRResult:
        lock = self._language_lock
        hint = None if lock is None else lock.hint(track)
        fallback = None if lock is None else lock.likely_language(track)
        try:
            return self._transcribe(audio, hint, fallback)
        except NoSpeechDetected:
            if lock is not None:
                lock.observe_no_speech(track)
            raise

    def _in_call_order(self, utterance: Utterance) -> Utterance:
        """The two tracks of a call are cut into chunks independently, so
        speech can be transcribed after speech that started later (e.g. a
        customer's long sentence and the ICR's short reply over it).
        Utterances are kept in the order they are added: such an utterance
        starts where the latest one does."""
        if self._latest_start is None or utterance.start_time >= self._latest_start:
            return utterance
        return replace(
            utterance,
            start_time=self._latest_start,
            end_time=max(utterance.end_time, self._latest_start),
        )

    def build_utterance(self, audio: bytes, start_offset: float = 0.0) -> Utterance:
        self._validate_input(audio, start_offset)
        asr_result = self._transcribe(audio)
        return self._build_single_utterance(
            audio, asr_result, start_offset, learn_roles=True
        )

    def build_utterances(
        self, audio: bytes, start_offset: float = 0.0
    ) -> list[Utterance]:
        self._validate_input(audio, start_offset)
        asr_result = self._transcribe(audio)
        if not asr_result.timed_text:
            return [self._build_single_utterance(audio, asr_result, start_offset)]

        if not all(isinstance(item, TimedText) for item in asr_result.timed_text):
            raise AudioPipelineError("ASR provider returned invalid timed text.")

        segments: list[DiarizedSegment] | None = None
        roles: dict[str, AISpeakerRole] | None = None
        try:
            segments, roles = self._diarize(audio)
            turns = align_timed_text_to_speakers(asr_result.timed_text, segments)
        except (AudioPipelineError, DiarizationError):
            logger.warning(
                "Diarization or speaker alignment failed; falling back to an unknown-role single utterance."
            )
            return [
                self._build_single_utterance(
                    audio,
                    asr_result,
                    start_offset,
                    diarization_segments=segments,
                    role_map=roles,
                )
            ]

        if not turns:
            logger.warning(
                "No diarized segments overlap the transcribed speech; falling back to an unknown-role utterance."
            )
            return [
                self._build_single_utterance(
                    audio,
                    asr_result,
                    start_offset,
                    diarization_segments=segments,
                    role_map=roles,
                )
            ]

        utterances: list[Utterance] = []
        for turn in turns:
            role = self._safe_domain_role(turn.speaker_id, roles)
            turn_result = replace(
                asr_result,
                transcript=turn.text,
                start_time=turn.start_time,
                end_time=turn.end_time,
            )
            languages = self._identify_languages(turn_result)
            utterances.append(
                self._create_utterance(turn_result, role, languages, start_offset)
            )
        return utterances

    @staticmethod
    def _validate_input(audio: bytes, start_offset: float) -> None:
        if not audio:
            raise AudioPipelineError("audio must not be empty.")
        if start_offset < 0:
            raise AudioPipelineError("start_offset must not be negative.")

    def _build_single_utterance(
        self,
        audio: bytes,
        asr_result: ASRResult,
        start_offset: float,
        *,
        diarization_segments: list[DiarizedSegment] | None = None,
        role_map: dict[str, AISpeakerRole] | None = None,
        learn_roles: bool = False,
        languages: tuple[str, ...] | None = None,
    ) -> Utterance:
        languages = languages or self._identify_languages(asr_result)
        role, speaker_id = self._resolve_role(
            audio,
            asr_result,
            diarization_segments=diarization_segments,
            role_map=role_map,
        )
        if learn_roles and speaker_id is not None:
            # What the speaker said can settle who they are (e.g. the ICR's
            # greeting); from then on their speech carries that role.
            learned = self._observe_speech(speaker_id, asr_result.transcript, None)
            if role == SpeakerRole.UNKNOWN and learned is not None:
                role = learned
        return self._create_utterance(asr_result, role, languages, start_offset)

    def _observe_speech(
        self, speaker_id: str, transcript: str, role: SpeakerRole | None
    ) -> SpeakerRole | None:
        try:
            learned = self._role_provider.observe_speech(
                speaker_id,
                transcript,
                role=_DOMAIN_TO_AI_ROLE[role] if role is not None else None,
            )
        except Exception:
            logger.exception("Role provider could not learn from speaker %r", speaker_id)
            return None
        domain_role = _AI_TO_DOMAIN_ROLE.get(learned) if learned is not None else None
        return None if domain_role in (None, SpeakerRole.UNKNOWN) else domain_role

    def _create_utterance(
        self,
        asr_result: ASRResult,
        role: SpeakerRole,
        languages: tuple[str, ...],
        start_offset: float,
    ) -> Utterance:
        try:
            return Utterance(
                utterance_id=self._id_factory(),
                transcript=asr_result.transcript,
                speaker_role=role,
                languages=languages,
                start_time=asr_result.start_time + start_offset,
                end_time=asr_result.end_time + start_offset,
                confidence=asr_result.confidence,
            )
        except ValueError as exc:
            raise AudioPipelineError(
                f"Provider results do not form a valid utterance: {exc}"
            ) from exc

    def _transcribe(
        self,
        audio: bytes,
        language_hint: str | None = None,
        fallback_language: str | None = None,
    ) -> ASRResult:
        with _measured("asr"):
            result = transcribe_in_supported_language(
                self._asr_provider, audio, language_hint, fallback_language
            )
        if not isinstance(result, ASRResult):
            raise AudioPipelineError("ASR provider returned an invalid result.")
        if not isinstance(result.transcript, str) or not result.transcript.strip():
            raise EmptyTranscriptError("ASR provider returned an empty transcript.")
        if result.end_time < result.start_time:
            raise AudioPipelineError("ASR provider returned end_time before start_time.")
        return result

    def _identify_languages(self, asr_result: ASRResult) -> tuple[str, ...]:
        with _measured("language"):
            result = self._language_provider.identify(asr_result.transcript)
        if not isinstance(result, LanguageIdentificationResult):
            raise AudioPipelineError("Language provider returned an invalid result.")

        codes: list[str] = []
        for span in result.languages:
            if not isinstance(span, LanguageSpan):
                raise AudioPipelineError("Language provider returned an invalid span.")
            if span.language not in codes:
                codes.append(span.language)

        return tuple(codes) if codes else (asr_result.detected_language,)

    def _resolve_role(
        self,
        audio: bytes,
        asr_result: ASRResult,
        *,
        diarization_segments: list[DiarizedSegment] | None = None,
        role_map: dict[str, AISpeakerRole] | None = None,
    ) -> tuple[SpeakerRole, str | None]:
        """The role of the speaker who said most of asr_result, and that
        speaker's id (None when no speaker could be told apart)."""
        try:
            if diarization_segments is None or role_map is None:
                segments, roles = self._diarize(audio)
            else:
                segments, roles = diarization_segments, role_map
            speaker_id = self._dominant_speaker(segments, asr_result)
            self._speaker_spans = [
                (s.start_time, s.end_time) for s in segments if s.speaker_id == speaker_id
            ]
            return self._safe_domain_role(speaker_id, roles), speaker_id
        except (AudioPipelineError, DiarizationError):
            logger.warning(
                "Unable to resolve a reliable speaker role for ASR result; using UNKNOWN."
            )
            return SpeakerRole.UNKNOWN, None

    def _diarize(
        self, audio: bytes
    ) -> tuple[list[DiarizedSegment], dict[str, AISpeakerRole]]:
        with _measured("diarization"):
            segments = self._diarization_provider.diarize(audio)
        if (
            not isinstance(segments, list)
            or not segments
            or not all(isinstance(s, DiarizedSegment) for s in segments)
        ):
            raise AudioPipelineError("Diarization provider returned no valid segments.")

        assignments = self._role_provider.identify_roles(segments)
        if not isinstance(assignments, list) or not all(
            isinstance(a, SpeakerRoleAssignment) for a in assignments
        ):
            raise AudioPipelineError("Role provider returned invalid assignments.")

        return segments, {a.speaker_id: a.role for a in assignments}

    @staticmethod
    def _safe_domain_role(
        speaker_id: str, roles: dict[str, AISpeakerRole]
    ) -> SpeakerRole:
        ai_role = roles.get(speaker_id)
        role = _AI_TO_DOMAIN_ROLE.get(ai_role) if ai_role is not None else None
        if role is None:
            logger.warning(
                "Speaker %r has no usable role mapping; preserving UNKNOWN state.",
                speaker_id,
            )
            return SpeakerRole.UNKNOWN
        return role

    @staticmethod
    def _dominant_speaker(
        segments: list[DiarizedSegment], asr_result: ASRResult
    ) -> str:
        overlaps: dict[str, float] = {}
        for segment in segments:
            overlap = min(segment.end_time, asr_result.end_time) - max(
                segment.start_time, asr_result.start_time
            )
            if overlap > 0:
                overlaps[segment.speaker_id] = (
                    overlaps.get(segment.speaker_id, 0.0) + overlap
                )
        if not overlaps:
            raise AudioPipelineError(
                "No diarized segment overlaps the transcribed speech."
            )
        return max(overlaps, key=lambda speaker_id: overlaps[speaker_id])


@dataclass(frozen=True)
class _SpeakerPart:
    """One speaker's part of a mixed chunk: where in the chunk it starts,
    its audio (WAV), and the chunk's diarization as the part sees it."""

    start: float
    audio: bytes
    segments: list[DiarizedSegment]
    roles: dict[str, AISpeakerRole]


def speaker_runs(
    segments: list[DiarizedSegment], min_turn_seconds: float
) -> list[tuple[str, float, float | None]]:
    """Who speaks in turn in a chunk: (speaker, seconds spoken, where to
    cut after them) per turn, the last with no cut. A turn shorter than
    min_turn_seconds (a "yes", a cough, a wrong label) is counted as part of
    the turn before it (or after it, at the start), so only clear changes
    of speaker are cut at."""
    runs: list[list] = []  # [speaker, start, end, spoken]
    for segment in sorted(segments, key=lambda s: s.start_time):
        length = max(segment.end_time - segment.start_time, 0.0)
        if runs and runs[-1][0] == segment.speaker_id:
            runs[-1][2] = max(runs[-1][2], segment.end_time)
            runs[-1][3] += length
        else:
            runs.append([segment.speaker_id, segment.start_time, segment.end_time, length])

    changed = True
    while changed and len(runs) > 1:
        changed = False
        for index, run in enumerate(runs):
            if run[3] >= min_turn_seconds:
                continue
            # Too short to be a turn of its own: joins a neighbour.
            other = runs[index - 1] if index > 0 else runs[index + 1]
            other[1] = min(other[1], run[1])
            other[2] = max(other[2], run[2])
            other[3] += run[3]
            del runs[index]
            changed = True
            break
        # Neighbours of the same speaker are one turn.
        merged: list[list] = []
        for run in runs:
            if merged and merged[-1][0] == run[0]:
                merged[-1][2] = max(merged[-1][2], run[2])
                merged[-1][3] += run[3]
            else:
                merged.append(run)
        runs = merged

    result: list[tuple[str, float, float | None]] = []
    for index, run in enumerate(runs):
        if index == len(runs) - 1:
            result.append((run[0], run[3], None))
            continue
        following = runs[index + 1]
        # In the gap between them; where they overlap, where the next begins.
        cut = (run[2] + following[1]) / 2 if following[1] >= run[2] else following[1]
        result.append((run[0], run[3], cut))
    return result


def _read_wav(audio: bytes) -> tuple[bytes, int, "wave._wave_params"]:
    with wave.open(io.BytesIO(audio), "rb") as source:
        params = source.getparams()
        return source.readframes(source.getnframes()), source.getframerate(), params


def _wav_slice(pcm: bytes, rate: int, params, start: float, end: float) -> bytes:
    frame = params.sampwidth * params.nchannels
    first = max(int(start * rate), 0) * frame
    last = min(int(end * rate) * frame, len(pcm))
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as target:
        target.setnchannels(params.nchannels)
        target.setsampwidth(params.sampwidth)
        target.setframerate(rate)
        target.writeframes(pcm[first:last])
    return buffer.getvalue()


@contextmanager
def _measured(provider: str) -> Iterator[None]:
    started = time.monotonic()
    try:
        yield
    except NoSpeechDetected:
        raise
    except Exception:
        PROVIDER_ERRORS.inc(provider)
        raise
    finally:
        PROVIDER_REQUEST_DURATION.observe(time.monotonic() - started, provider)


# Continuing an utterance: speech the time limit cut is joined back up, but
# an utterance never grows past this, so one is never kept open for good
# (e.g. when line noise hides every pause).
_MAX_CONTINUED_UTTERANCE_SECONDS = 30.0
# A word cut in half by a chunk boundary can be heard in both chunks; at most
# this many repeated words are dropped where two chunks meet.
_MAX_BOUNDARY_OVERLAP_WORDS = 3
_BOUNDARY_PUNCTUATION = string.punctuation + "।॥…“”‘’"


def _heard_language(languages: tuple[str, ...], detected_language: str) -> str:
    """The Indian language the text was identified as, if any, else the
    language the ASR reported. The text's identification is independent of
    the ASR's language hint, so it shows when a locked language is wrong."""
    for language in languages:
        if language in INDIC_LANGUAGES:
            return language
    return detected_language


def _can_continue(open_utterance: Utterance, utterance: Utterance) -> bool:
    # Diarization labels are per chunk, so only a resolved role can tell
    # speakers apart: two different known roles never merge.
    roles = {open_utterance.speaker_role, utterance.speaker_role} - {SpeakerRole.UNKNOWN}
    if len(roles) > 1:
        return False
    return utterance.end_time - open_utterance.start_time <= _MAX_CONTINUED_UTTERANCE_SECONDS


def _combined(
    earlier: VoiceFeatures | None, later: VoiceFeatures | None
) -> VoiceFeatures | None:
    if earlier is None or later is None:
        return earlier or later
    return earlier.combined_with(later)


def _continue_utterance(open_utterance: Utterance, utterance: Utterance) -> Utterance:
    confidences = (open_utterance.confidence, utterance.confidence)
    return replace(
        open_utterance,
        transcript=_join_transcripts(open_utterance.transcript, utterance.transcript),
        speaker_role=(
            open_utterance.speaker_role
            if open_utterance.speaker_role != SpeakerRole.UNKNOWN
            else utterance.speaker_role
        ),
        languages=tuple(dict.fromkeys(open_utterance.languages + utterance.languages)),
        end_time=max(open_utterance.end_time, utterance.end_time),
        confidence=None if None in confidences else min(confidences),
    )


def _join_transcripts(previous: str, addition: str) -> str:
    """previous + addition, without repeating the words heard in both chunks
    ("calling about" + "about my" -> "calling about my")."""
    previous_words = previous.split()
    added_words = addition.split()
    longest = min(_MAX_BOUNDARY_OVERLAP_WORDS, len(previous_words), len(added_words))
    for size in range(longest, 0, -1):
        tail = [_boundary_key(word) for word in previous_words[-size:]]
        head = [_boundary_key(word) for word in added_words[:size]]
        if tail == head and all(tail):
            added_words = added_words[size:]
            break
    if not added_words:
        return previous
    return f"{previous.rstrip()} {' '.join(added_words)}"


def _boundary_key(word: str) -> str:
    return word.strip(_BOUNDARY_PUNCTUATION).casefold()


# A settled line this short ("ok", "yes sir") is found in a longer open line
# only at its end, where the open line was carried on from it; anywhere
# else it is as likely someone else's "ok".
_SHORT_SETTLED_WORDS = 3


def _continues(open_transcript: str, said: str) -> bool:
    """Whether a settled line is part of an open one: its words, whole and
    in order, inside the open line's words."""
    words = [key for key in map(_boundary_key, said.split()) if key]
    open_words = [key for key in map(_boundary_key, open_transcript.split()) if key]
    if not words or len(words) > len(open_words):
        return False
    if len(words) < _SHORT_SETTLED_WORDS:
        return open_words[-len(words) :] == words
    return any(
        open_words[start : start + len(words)] == words
        for start in range(len(open_words) - len(words) + 1)
    )
