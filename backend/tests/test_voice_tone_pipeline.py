"""Live lines get their voice tone from the audio pipeline, the tone reaches
the sentiment prompt as a hint, and an agitated voice moves a neutral line
one step at most."""

import io
import itertools
import json
import wave

import numpy as np

from app.ai.asr.provider import ASRProvider, ASRResult
from app.ai.language.provider import (
    LanguageIdentificationProvider,
    LanguageIdentificationResult,
    LanguageSpan,
)
from app.ai.llm.client import LLMResponse
from app.ai.llm.transcript import numbered_transcript
from app.ai.sentiment.llm_provider import LLMSentimentProvider
from app.ai.sentiment.provider import UtteranceSentiment
from app.ai.speaker.provider import (
    DiarizationProvider,
    DiarizedSegment,
    RoleIdentificationProvider,
    SpeakerRole as AISpeakerRole,
    SpeakerRoleAssignment,
)
from app.domain.conversation import Conversation
from app.domain.sentiment import SentimentLabel
from app.domain.utterance import SpeakerRole, Utterance
from app.domain.voice_tone import VoiceCue, VoiceTone
from app.services.audio_processing_pipeline import AudioProcessingPipeline
from tests.test_voice_tone import _voice

RATE = 16000


def _wav(samples: np.ndarray) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(RATE)
        target.writeframes((np.clip(samples, -1, 0.999) * 32768).astype("<i2").tobytes())
    return out.getvalue()


class _ASR(ASRProvider):
    """Hears six words over the whole chunk."""

    def transcribe(self, audio):
        with wave.open(io.BytesIO(audio)) as source:
            seconds = source.getnframes() / source.getframerate()
        return ASRResult("one two three four five six", "en", 0.0, seconds, 0.9)


class _Language(LanguageIdentificationProvider):
    def identify(self, text):
        return LanguageIdentificationResult([LanguageSpan("en", 0.9)])


class _Diarizer(DiarizationProvider):
    def __init__(self, segments=None):
        self.segments = segments

    def diarize(self, audio):
        return self.segments


class _Roles(RoleIdentificationProvider):
    def identify_roles(self, segments):
        return [SpeakerRoleAssignment(s.speaker_id, AISpeakerRole.CUSTOMER, 0.9) for s in segments]

    def observe_speech(self, speaker_id, transcript, role=None):
        return role

    def take_settled_lines(self):
        return []


class _Workflow:
    def __init__(self):
        self.lines: list[Utterance] = []

    def process_utterance(self, call_id, utterance):
        self.lines.append(utterance)

    def process_utterance_update(self, call_id, utterance):
        self.lines[-1] = utterance


def _pipeline(voice_tone=True, segments=None):
    workflow = _Workflow()
    ids = itertools.count()
    pipeline = AudioProcessingPipeline(
        _ASR(), _Language(), _Diarizer(segments), _Roles(), workflow,
        id_factory=lambda: f"u{next(ids)}", voice_tone=voice_tone,
    )
    return pipeline, workflow


def _say(pipeline, samples, offset, **kwargs):
    kwargs.setdefault("track", "inbound")
    kwargs.setdefault("speaker_role", SpeakerRole.CUSTOMER)
    pipeline.process_audio("call-1", _wav(samples), offset, **kwargs)


def test_lines_get_a_voice_tone_against_the_speakers_own_voice():
    pipeline, workflow = _pipeline()
    for index in range(3):
        _say(pipeline, _voice(130, seed=index), index * 3.0)
    _say(pipeline, _voice(130 * 2 ** (4 / 12), level=0.25), 9.0)

    tones = [line.voice_tone for line in workflow.lines]
    assert tones[0] is not None and tones[0].cue is None  # no baseline yet
    assert tones[2].cue == VoiceCue.CALM
    assert tones[3].cue == VoiceCue.AGITATED
    assert tones[3].pitch_change_semitones > 3


def test_tracks_keep_separate_baselines():
    pipeline, workflow = _pipeline()
    for index in range(2):
        _say(pipeline, _voice(110, seed=index), index * 3.0)
        _say(pipeline, _voice(230, seed=index), index * 3.0 + 1, track="outbound", speaker_role=SpeakerRole.ICR)
    _say(pipeline, _voice(230), 7.0, track="outbound", speaker_role=SpeakerRole.ICR)
    assert workflow.lines[-1].voice_tone.cue == VoiceCue.CALM


def test_a_line_carried_on_over_chunks_is_judged_as_a_whole():
    pipeline, workflow = _pipeline()
    for index in range(2):
        _say(pipeline, _voice(130, seed=index), index * 3.0)
    _say(pipeline, _voice(130, level=0.3), 6.0, ends_utterance=False)
    _say(pipeline, _voice(130, level=0.3), 8.5, continues_previous=True)

    assert len(workflow.lines) == 3
    joined = workflow.lines[-1].voice_tone
    assert joined.cue in (VoiceCue.RAISED, VoiceCue.AGITATED)
    # Twelve words over the two chunks.
    assert joined.speaking_rate == workflow.lines[-1].voice_tone.speaking_rate
    assert round(joined.speaking_rate * workflow.lines[-1].duration) == 12


def test_mixed_audio_measures_only_the_lines_speaker():
    # The customer speaks in the first half; someone else, much higher and
    # louder, in the second.
    segments = [DiarizedSegment("spk_0", 0.0, 2.5, 0.9), DiarizedSegment("spk_1", 2.5, 3.0, 0.9)]
    pipeline, workflow = _pipeline(segments=segments)
    for index in range(3):
        chunk = np.concatenate((_voice(130, seed=index), _voice(300, seconds=0.5, level=0.4)))
        pipeline.process_audio("call-1", _wav(chunk), index * 3.0)
    tone = workflow.lines[-1].voice_tone
    assert tone.pitch_hz is not None and abs(tone.pitch_hz - 130) < 10
    assert tone.cue == VoiceCue.CALM


def test_voice_tone_off_leaves_lines_as_before():
    pipeline, workflow = _pipeline(voice_tone=False)
    _say(pipeline, _voice(130), 0.0)
    assert workflow.lines[0].voice_tone is None


def test_unmeasurable_audio_never_fails_the_line():
    pipeline, workflow = _pipeline()
    _say(pipeline, np.zeros(RATE * 2), 0.0)
    assert workflow.lines[0].voice_tone is None
    assert workflow.lines[0].transcript


# ---- The sentiment prompt and the one-step nudge ----


def _line(number, text, cue=None, role=SpeakerRole.CUSTOMER):
    tone = None if cue is None else VoiceTone(cue, 150.0, 1.0, -20.0, 2.5, 4.0, 7.0, 1.3)
    return Utterance(f"u{number}", text, role, ("en",), number, number + 1, voice_tone=tone)


def _conversation(*lines):
    call = Conversation(call_id="call-1")
    for line in lines:
        call.add_utterance(line)
    return call


def test_raised_and_agitated_customer_lines_are_tagged_in_the_prompt():
    call = _conversation(
        _line(1, "Hello", VoiceCue.CALM),
        _line(2, "Where is my car", VoiceCue.RAISED),
        _line(3, "Sir please wait", VoiceCue.AGITATED, role=SpeakerRole.ICR),
        _line(4, "This is the third time", VoiceCue.AGITATED),
    )
    text = numbered_transcript(call, voice_hints=True)
    assert "[1] CUSTOMER: Hello\n" in text
    assert "[2] CUSTOMER: Where is my car [voice: raised]" in text
    assert "[3] ICR: Sir please wait\n" in text
    assert text.endswith("[4] CUSTOMER: This is the third time [voice: agitated]")
    assert "[voice" not in numbered_transcript(call)


class _LLM:
    def __init__(self, answer):
        self.answer = answer
        self.prompts = []

    def complete(self, request):
        self.prompts.append(request.prompt)
        return LLMResponse(text=json.dumps(self.answer))


def _rate(voice_hints, labels):
    call = _conversation(
        _line(1, "I booked a service", VoiceCue.AGITATED),
        _line(2, "It is still not ready", VoiceCue.AGITATED),
        _line(3, "Okay", VoiceCue.RAISED),
        _line(4, "Fine", VoiceCue.AGITATED),
    )
    llm = _LLM(
        {
            "label": "NEUTRAL",
            "confidence": 0.8,
            "evidence": "The customer asks about the service.",
            "lines": [
                {"line": n, "label": label, "confidence": 0.8}
                for n, label in enumerate(labels, start=1)
            ],
        }
    )
    result = LLMSentimentProvider(llm, voice_hints=voice_hints).analyze(call)
    return result, llm.prompts[0]


def test_an_agitated_voice_moves_only_a_neutral_line_and_only_one_step():
    result, prompt = _rate(True, ["NEUTRAL", "NEGATIVE", "NEUTRAL", "POSITIVE"])
    tones = {line.utterance_id: line for line in result.lines}

    assert tones["u1"].label == SentimentLabel.NEGATIVE and tones["u1"].voice_adjusted
    assert tones["u2"].label == SentimentLabel.NEGATIVE and not tones["u2"].voice_adjusted
    # Raised (not agitated) is only a hint; positive words stay positive.
    assert tones["u3"].label == SentimentLabel.NEUTRAL
    assert tones["u4"].label == SentimentLabel.POSITIVE
    # The call's overall tone is the model's, not nudged.
    assert result.label == SentimentLabel.NEUTRAL
    assert "[voice: agitated]" in prompt and "Use it only as a hint" in prompt


def test_without_voice_hints_nothing_changes():
    result, prompt = _rate(False, ["NEUTRAL", "NEGATIVE", "NEUTRAL", "POSITIVE"])
    assert {line.label for line in result.lines if line.utterance_id == "u1"} == {SentimentLabel.NEUTRAL}
    assert "[voice" not in prompt and "hint" not in prompt


def test_the_adjustment_is_kept_on_the_line():
    call = _conversation(_line(1, "I booked a service", VoiceCue.AGITATED))
    result, _ = _rate(True, ["NEUTRAL"])
    call.annotate_utterances(ratings=[r for r in result.lines if r.utterance_id == "u1"])
    stored = call.utterances[0]
    assert stored.sentiment == SentimentLabel.NEGATIVE and stored.sentiment_voice_adjusted


# ---- Stored with the line ----

from app.infrastructure.database.repositories.conversation_repository import (  # noqa: E402
    PostgresConversationRepository,
)
from tests.test_postgresql_persistence import engine, session_factory  # noqa: E402,F401


def test_voice_tone_is_stored_and_read_back(session_factory):  # noqa: F811
    repo = PostgresConversationRepository(session_factory)
    call = _conversation(
        _line(1, "Hello", VoiceCue.AGITATED),
        _line(2, "No tone"),
        Utterance(
            "u3", "First line", SpeakerRole.CUSTOMER, ("en",), 3, 4,
            voice_tone=VoiceTone(None, None, None, -25.0, 1.5),
        ),
    )
    call.annotate_utterances(
        ratings=[
            UtteranceSentiment(
                "u1", SentimentLabel.NEGATIVE, 0.8, "Hello", voice_adjusted=True
            )
        ]
    )
    repo.save(call)

    lines = repo.get("call-1").utterances
    assert lines[0].voice_tone.cue == VoiceCue.AGITATED
    assert lines[0].voice_tone.loudness_change_db == 7.0
    assert lines[0].sentiment_voice_adjusted
    assert lines[1].voice_tone is None and not lines[1].sentiment_voice_adjusted
    assert lines[2].voice_tone.cue is None and lines[2].voice_tone.loudness_db == -25.0
