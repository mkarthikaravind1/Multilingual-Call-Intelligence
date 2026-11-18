"""Fitting a call summary into the DLT-approved SMS templates."""

import pytest

from app.ai.sentiment.provider import SentimentLabel, SentimentResult
from app.domain.complaint_coverage import ComplaintCoverageStatus
from app.domain.post_call_summary import ComplaintSummary, PostCallSummary
from app.messaging.dlt_templates import (
    DLT_VARIABLE,
    VARIABLE_MAX_CHARS,
    DltSmsTemplates,
    DltTemplate,
    short_phrase,
    template_wording,
)
from app.messaging.sms_length import sms_parts


def complaint(description: str = "Vehicle was not ready on time.", category: str = "Turnaround Time"):
    return ComplaintSummary(
        category=category,
        description=description,
        status=ComplaintCoverageStatus.DETECTED,
        evidence="It was not ready.",
    )


def summary(**overrides) -> PostCallSummary:
    values = {
        "call_id": "CALL-1042",
        "overall_summary": "The customer reported a delay.",
        "languages": ("en",),
        "sentiment": SentimentResult(SentimentLabel.NEGATIVE, 0.8, "Upset."),
        "complaints": (),
        "unresolved_issues": (),
        "actions_promised": (),
        "follow_up_required": True,
        "customer_summary": "We will call you back today.",
    }
    values.update(overrides)
    return PostCallSummary(**values)


TEMPLATES = DltSmsTemplates("Acme Motors")


def test_concern_and_next_step_fill_the_full_template():
    fitted = TEMPLATES.fit(
        summary(sms_concern="Late car delivery", sms_next_step="Call back by 6 pm today.")
    )

    assert fitted.template is DltTemplate.FULL
    assert fitted.variables == ("CALL-1042", "Late car delivery", "Call back by 6 pm today")
    assert fitted.text == (
        "Dear Customer, thank you for calling Acme Motors. Ref: CALL-1042. "
        "Your concern: Late car delivery. Next step: Call back by 6 pm today. "
        "We will keep you updated. - Acme Motors"
    )


def test_a_concern_without_a_next_step_fills_the_concern_template():
    fitted = TEMPLATES.fit(summary(sms_concern="Late car delivery"))

    assert fitted.template is DltTemplate.CONCERN
    assert fitted.variables == ("CALL-1042", "Late car delivery")
    assert DLT_VARIABLE not in fitted.text


def test_nothing_usable_fills_the_general_template():
    fitted = TEMPLATES.fit(summary())

    assert fitted.template is DltTemplate.GENERAL
    assert fitted.variables == ("CALL-1042",)
    assert "Your call reference is CALL-1042." in fitted.text


def test_without_short_phrases_the_complaint_and_promised_action_are_used():
    fitted = TEMPLATES.fit(
        summary(
            complaints=(complaint("Car not ready on time"),),
            actions_promised=("Will arrange a pickup tomorrow and call", "Call back tomorrow"),
        )
    )

    assert fitted.template is DltTemplate.FULL
    # The first action is too long to send whole, so the next one is used.
    assert fitted.variables == ("CALL-1042", "Car not ready on time", "Call back tomorrow")


def test_a_long_or_tamil_complaint_falls_back_to_its_category():
    fitted = TEMPLATES.fit(summary(complaints=(complaint("வண்டி நேரத்திற்கு தயாராகவில்லை"),)))

    assert fitted.variables == ("CALL-1042", "Turnaround Time concern")


def test_a_phrase_is_never_cut_short():
    too_long = "Refund in three working days, by bank"
    assert len(too_long) > VARIABLE_MAX_CHARS

    fitted = TEMPLATES.fit(summary(sms_concern="Refund delay", sms_next_step=too_long))

    assert fitted.template is DltTemplate.CONCERN
    assert too_long not in fitted.text


@pytest.mark.parametrize(
    "value, expected",
    [
        ("  Late   car  delivery. ", "Late car delivery"),
        ("Bill shows Rs 4,500 extra", "Bill shows Rs 4,500 extra"),
        ("x" * VARIABLE_MAX_CHARS, "x" * VARIABLE_MAX_CHARS),
        ("x" * (VARIABLE_MAX_CHARS + 1), ""),
        ("Price {wrong} [check]", ""),
        ("கட்டணம் அதிகம்", ""),
        ("Café", ""),
        ("", ""),
    ],
)
def test_short_phrase(value, expected):
    assert short_phrase(value) == expected


def test_every_full_template_stays_within_two_parts():
    full = "x" * VARIABLE_MAX_CHARS
    fitted = DltSmsTemplates("Acme Motors Private Limited").fit(
        summary(call_id="CALL-123456789", sms_concern=full, sms_next_step=full)
    )

    assert fitted.template is DltTemplate.FULL
    assert sms_parts(fitted.text) <= 2


def test_a_template_over_the_part_limit_becomes_the_general_one():
    fitted = DltSmsTemplates("Acme Motors", sms_max_parts=1).fit(
        summary(sms_concern="Late car delivery", sms_next_step="Call back today")
    )

    assert fitted.template is DltTemplate.GENERAL


def test_wording_for_dlt_keeps_one_slot_per_variable():
    assert template_wording(DltTemplate.FULL, "Acme").count(DLT_VARIABLE) == 3
    assert template_wording(DltTemplate.CONCERN, "Acme").count(DLT_VARIABLE) == 2
    assert template_wording(DltTemplate.GENERAL, "Acme").count(DLT_VARIABLE) == 1
    assert "{brand}" not in template_wording(DltTemplate.FULL, "Acme")


def test_a_brand_name_is_required():
    with pytest.raises(ValueError, match="brand"):
        DltSmsTemplates("  ")
