"""How the executive spoke on a call, as an AI model judged it from the
transcript: politeness, clarity and empathy, each Good, Moderate or Bad,
an overall grade and the reason in one line.

It is the model's opinion, not a measurement, and is shown as an estimate.
"""

from dataclasses import dataclass
from enum import Enum


class Grade(str, Enum):
    GOOD = "good"
    MODERATE = "moderate"
    BAD = "bad"

    @property
    def label(self) -> str:
        return self.value.capitalize()


@dataclass(frozen=True)
class CommunicationRating:
    call_id: str
    overall: Grade
    politeness: Grade
    clarity: Grade
    empathy: Grade
    # One line on why, in English.
    reason: str
    # When it was made (epoch seconds), and by which model.
    rated_at: float
    model: str = ""

    def __post_init__(self) -> None:
        if not self.call_id.strip():
            raise ValueError("call_id must not be empty.")
        for name in ("overall", "politeness", "clarity", "empathy"):
            if not isinstance(getattr(self, name), Grade):
                raise TypeError(f"{name} must be a Grade.")
