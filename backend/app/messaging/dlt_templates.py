"""Fitting a call summary into DLT-approved SMS templates.

Business SMS in India must match a template registered on DLT word for
word; only its {#var#} slots may change, each up to about 30 characters.
A free-form AI summary cannot be sent, so the summary's short phrases
(sms_concern, sms_next_step) fill one of three templates:

- FULL:    call reference, concern and next step
- CONCERN: call reference and concern (nothing was agreed)
- GENERAL: call reference only

The wording here must match the wording DLT approved: the SMS provider
sends only the template id and the slot values, and this text is what is
recorded as sent. A phrase is used whole or not at all: cutting "Refund in
3 working days" short could promise the customer something else.
"""

import re
from dataclasses import dataclass
from enum import Enum

from app.domain.post_call_summary import PostCallSummary
from app.messaging.sms_length import sms_parts

VARIABLE_MAX_CHARS = 30
DLT_VARIABLE = "{#var#}"

# Plain letters, digits and punctuation that are one GSM character each,
# so a filled template stays in the cheaper 160/153-character encoding.
_SAFE_VARIABLE = re.compile(r"[A-Za-z0-9 .,\-'/&()%:#+]+")
_SPACES = re.compile(r"\s+")


class DltTemplate(Enum):
    FULL = "full"
    CONCERN = "concern"
    GENERAL = "general"


_WORDING = {
    DltTemplate.FULL: (
        "Dear Customer, thank you for calling {brand}. Ref: {#var#}. "
        "Your concern: {#var#}. Next step: {#var#}. We will keep you updated. - {brand}"
    ),
    DltTemplate.CONCERN: (
        "Dear Customer, thank you for calling {brand}. Ref: {#var#}. "
        "We have noted your concern: {#var#}. Our team will update you soon. - {brand}"
    ),
    DltTemplate.GENERAL: (
        "Dear Customer, thank you for calling {brand}. Your call reference is {#var#}. "
        "We will follow up with you if needed. - {brand}"
    ),
}


@dataclass(frozen=True)
class FittedSms:
    template: DltTemplate
    variables: tuple[str, ...]
    text: str


def template_wording(template: DltTemplate, brand: str) -> str:
    """The template as it is submitted to DLT, with its {#var#} slots."""
    return _WORDING[template].replace("{brand}", brand)


def short_phrase(value: str) -> str:
    """value as a template slot, or "" when it cannot be one whole (too long,
    or with characters outside the plain GSM set)."""
    phrase = _SPACES.sub(" ", value).strip().rstrip(".").strip()
    if not phrase or len(phrase) > VARIABLE_MAX_CHARS:
        return ""
    return phrase if _SAFE_VARIABLE.fullmatch(phrase) else ""


class DltSmsTemplates:
    def __init__(self, brand: str, sms_max_parts: int = 3) -> None:
        if not brand.strip():
            raise ValueError("The brand name in the SMS templates must not be empty.")
        self._brand = brand.strip()
        self._sms_max_parts = sms_max_parts

    def fit(self, summary: PostCallSummary) -> FittedSms:
        reference = short_phrase(summary.call_id) or summary.call_id[:VARIABLE_MAX_CHARS]
        concern = short_phrase(summary.sms_concern) or self._fallback_concern(summary)
        next_step = short_phrase(summary.sms_next_step) or next(
            (p for p in map(short_phrase, summary.actions_promised) if p), ""
        )
        if concern and next_step:
            fitted = self._fill(DltTemplate.FULL, reference, concern, next_step)
        elif concern:
            fitted = self._fill(DltTemplate.CONCERN, reference, concern)
        else:
            fitted = self._fill(DltTemplate.GENERAL, reference)
        if self._sms_max_parts > 0 and sms_parts(fitted.text) > self._sms_max_parts:
            # Only a long brand name gets here.
            return self._fill(DltTemplate.GENERAL, reference)
        return fitted

    def _fill(self, template: DltTemplate, *variables: str) -> FittedSms:
        text = template_wording(template, self._brand)
        for variable in variables:
            text = text.replace(DLT_VARIABLE, variable, 1)
        return FittedSms(template=template, variables=variables, text=text)

    @staticmethod
    def _fallback_concern(summary: PostCallSummary) -> str:
        if not summary.complaints:
            return ""
        first = summary.complaints[0]
        return short_phrase(first.description) or short_phrase(f"{first.category} concern")
