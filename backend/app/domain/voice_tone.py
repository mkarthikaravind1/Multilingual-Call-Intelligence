"""How a line sounded, beside what was said (see app.audio.voice_tone)."""

from dataclasses import dataclass
from enum import Enum


class VoiceCue(str, Enum):
    CALM = "calm"
    RAISED = "raised"
    AGITATED = "agitated"


@dataclass(frozen=True)
class VoiceTone:
    """A line's voice cue, with the numbers it was judged from. The
    differences are against the speaker's usual; None (and no cue) until
    the speaker has said enough to have one."""

    cue: VoiceCue | None
    pitch_hz: float | None
    pitch_range_semitones: float | None
    loudness_db: float
    speaking_rate: float | None
    pitch_change_semitones: float | None = None
    loudness_change_db: float | None = None
    rate_ratio: float | None = None

    def to_dict(self) -> dict:
        return {
            "pitch_hz": _rounded(self.pitch_hz, 1),
            "pitch_range_semitones": _rounded(self.pitch_range_semitones, 2),
            "loudness_db": _rounded(self.loudness_db, 1),
            "speaking_rate": _rounded(self.speaking_rate, 2),
            "pitch_change_semitones": _rounded(self.pitch_change_semitones, 2),
            "loudness_change_db": _rounded(self.loudness_change_db, 1),
            "rate_ratio": _rounded(self.rate_ratio, 2),
        }

    @staticmethod
    def from_stored(cue: str | None, numbers: dict | None) -> "VoiceTone | None":
        if not numbers:
            return None
        try:
            return VoiceTone(
                cue=VoiceCue(cue) if cue else None,
                pitch_hz=numbers.get("pitch_hz"),
                pitch_range_semitones=numbers.get("pitch_range_semitones"),
                loudness_db=float(numbers["loudness_db"]),
                speaking_rate=numbers.get("speaking_rate"),
                pitch_change_semitones=numbers.get("pitch_change_semitones"),
                loudness_change_db=numbers.get("loudness_change_db"),
                rate_ratio=numbers.get("rate_ratio"),
            )
        except (KeyError, TypeError, ValueError):
            return None


def _rounded(value: float | None, digits: int) -> float | None:
    return None if value is None else round(float(value), digits)
