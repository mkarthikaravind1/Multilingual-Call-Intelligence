"""MSG91 as the customer-summary delivery provider.

Every HTTP call goes to an httpx.MockTransport; nothing is ever sent."""

import json

import httpx
import pytest

from app.ai.sentiment.provider import SentimentLabel, SentimentResult
from app.composition.services import (
    build_customer_summary_delivery_service,
    create_customer_summary_delivery_provider,
)
from app.core.config import Settings
from app.core.production_checks import configuration_problems
from app.domain.customer_contact import ConsentStatus, CustomerContact, MessagingChannel
from app.domain.customer_summary_delivery import DeliveryStatus
from app.domain.post_call_summary import PostCallSummary
from app.messaging.dlt_templates import DltSmsTemplates, DltTemplate
from app.messaging.msg91_provider import (
    FLOW_URL,
    OUTCOME_UNKNOWN_ID,
    Msg91DeliveryProvider,
    Msg91Error,
    indian_mobile,
)
from app.services.customer_summary_delivery_service import CustomerSummaryDeliveryService
from app.services.customer_summary_message_service import CustomerSummaryMessageService
from app.services.customer_summary_repository import InMemoryCustomerSummaryDeliveryRepository

TEMPLATE_IDS = {
    DltTemplate.FULL: "tpl-full",
    DltTemplate.CONCERN: "tpl-concern",
    DltTemplate.GENERAL: "tpl-general",
}


class Msg91:
    """A scripted MSG91: each request pops the next response."""

    def __init__(self, *responses) -> None:
        self.responses = list(responses)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    @property
    def payloads(self) -> list[dict]:
        return [json.loads(request.content) for request in self.requests]


def accepted(request_id: str = "3763646c3058373530393831") -> httpx.Response:
    return httpx.Response(200, json={"type": "success", "message": request_id})


def provider(msg91: Msg91, **kwargs) -> Msg91DeliveryProvider:
    return Msg91DeliveryProvider(
        auth_key="msg91-test-key",
        template_ids=TEMPLATE_IDS,
        client=httpx.Client(transport=httpx.MockTransport(msg91)),
        sleep=lambda seconds: None,
        **kwargs,
    )


def contact(**overrides) -> CustomerContact:
    values = {
        "customer_id": "C-1",
        "phone_number": "+91 98450 00001",
        "preferred_channel": MessagingChannel.SMS,
        "consent_status": ConsentStatus.GRANTED,
    }
    values.update(overrides)
    return CustomerContact(**values)


def summary(**overrides) -> PostCallSummary:
    values = {
        "call_id": "CALL-1042",
        "overall_summary": "The customer reported a delay.",
        "languages": ("en",),
        "sentiment": SentimentResult(SentimentLabel.NEGATIVE, 0.8, "Upset about the delay."),
        "complaints": (),
        "unresolved_issues": (),
        "actions_promised": (),
        "follow_up_required": True,
        "customer_summary": "We will call you back today with your delivery date.",
        "sms_concern": "Late car delivery",
        "sms_next_step": "Call back by 6 pm today",
    }
    values.update(overrides)
    return PostCallSummary(**values)


def fitted(**overrides):
    return DltSmsTemplates("Acme Motors").fit(summary(**overrides))


def send(msg91: Msg91, template=None, **kwargs) -> str:
    return provider(msg91, **kwargs).send_summary_once(
        contact(),
        "ignored: only the template is sent",
        MessagingChannel.SMS,
        "customer-summary:CALL-1042:C-1:sms",
        template=fitted() if template is None else template,
    )


# ---- Request format ----

def test_sends_the_template_id_and_slots_with_the_auth_key():
    msg91 = Msg91(accepted("req-77"))

    assert send(msg91) == "req-77"

    (request,) = msg91.requests
    assert request.method == "POST"
    assert str(request.url) == FLOW_URL
    assert request.headers["authkey"] == "msg91-test-key"
    assert msg91.payloads[0] == {
        "template_id": "tpl-full",
        "short_url": "0",
        "recipients": [
            {
                "mobiles": "919845000001",
                "var1": "CALL-1042",
                "var2": "Late car delivery",
                "var3": "Call back by 6 pm today",
            }
        ],
    }


def test_each_template_goes_out_under_its_own_id():
    msg91 = Msg91(accepted())

    send(msg91, template=fitted(sms_concern="", sms_next_step=""))

    assert msg91.payloads[0]["template_id"] == "tpl-general"
    assert msg91.payloads[0]["recipients"][0] == {"mobiles": "919845000001", "var1": "CALL-1042"}


@pytest.mark.parametrize(
    "number, expected",
    [
        ("+919845000001", "919845000001"),
        ("9845000001", "919845000001"),
        ("09845000001", "919845000001"),
        ("91 98450-00001", "919845000001"),
    ],
)
def test_indian_mobile(number, expected):
    assert indian_mobile(number) == expected


@pytest.mark.parametrize("number", ["+14155550100", "4422334455", "12345", ""])
def test_a_number_that_is_not_an_indian_mobile_is_refused(number):
    with pytest.raises(Msg91Error, match="Indian mobile"):
        indian_mobile(number)


def test_free_text_is_never_sent():
    msg91 = Msg91()
    sender = provider(msg91)

    with pytest.raises(Msg91Error, match="DLT templates"):
        sender.send_summary(contact(), "Free text", MessagingChannel.SMS)
    with pytest.raises(Msg91Error, match="none was fitted"):
        sender.send_summary_once(contact(), "Free text", MessagingChannel.SMS, "key")
    with pytest.raises(Msg91Error, match="whatsapp"):
        sender.send_summary_once(
            contact(), "Free text", MessagingChannel.WHATSAPP, "key", template=fitted()
        )
    assert msg91.requests == []


# ---- Replies ----

def test_an_error_reply_with_http_200_is_a_failure():
    msg91 = Msg91(httpx.Response(200, json={"type": "error", "message": "Template not approved"}))

    with pytest.raises(Msg91Error, match="Template not approved"):
        send(msg91)


def test_a_rejected_auth_key_is_a_failure():
    with pytest.raises(Msg91Error, match="auth key"):
        send(Msg91(httpx.Response(401, json={"type": "error", "message": "Unauthorized"})))


def test_a_4xx_reply_is_a_failure_and_not_retried():
    msg91 = Msg91(httpx.Response(400, text="Invalid mobile"))

    with pytest.raises(Msg91Error, match="HTTP 400: Invalid mobile"):
        send(msg91, retry_attempts=3)
    assert len(msg91.requests) == 1


def test_a_success_without_a_request_id_is_a_failure():
    with pytest.raises(Msg91Error, match="no request id"):
        send(Msg91(httpx.Response(200, json={"type": "success"})))


# ---- Retries: never two SMS ----

def test_a_failed_connection_is_retried():
    msg91 = Msg91(httpx.ConnectError("refused"), httpx.ConnectTimeout("slow"), accepted("req-3"))

    assert send(msg91, retry_attempts=2) == "req-3"
    assert len(msg91.requests) == 3


def test_a_failed_connection_without_retries_left_is_a_failure():
    msg91 = Msg91(httpx.ConnectError("refused"), httpx.ConnectError("refused"))

    with pytest.raises(Msg91Error, match="unreachable"):
        send(msg91, retry_attempts=1)


def test_429_is_retried():
    msg91 = Msg91(httpx.Response(429), accepted("req-4"))

    assert send(msg91, retry_attempts=1) == "req-4"


@pytest.mark.parametrize(
    "outcome",
    [httpx.ReadTimeout("no reply"), httpx.Response(502), httpx.Response(500)],
)
def test_an_unknown_outcome_is_taken_as_sent_and_not_retried(outcome):
    msg91 = Msg91(outcome, accepted())

    assert send(msg91, retry_attempts=3) == OUTCOME_UNKNOWN_ID
    assert len(msg91.requests) == 1


# ---- Set-up ----

def test_every_template_id_is_required():
    with pytest.raises(ValueError, match="general"):
        Msg91DeliveryProvider(
            auth_key="key", template_ids={**TEMPLATE_IDS, DltTemplate.GENERAL: " "}
        )
    with pytest.raises(ValueError, match="auth key"):
        Msg91DeliveryProvider(auth_key="", template_ids=TEMPLATE_IDS)


def msg91_settings(**values) -> Settings:
    defaults = {
        "customer_summary_delivery_provider": "msg91",
        "msg91_auth_key": "msg91-test-key",
        "msg91_dlt_entity_id": "1101000000000000001",
        "msg91_template_id_full": "tpl-full",
        "msg91_template_id_concern": "tpl-concern",
        "msg91_template_id_general": "tpl-general",
        "customer_summary_sms_sender_id": "ACMEMO",
        "sms_brand_name": "Acme Motors",
    }
    defaults.update(values)
    return Settings(_env_file=None, **defaults)  # type: ignore[call-arg]


def test_factory_builds_msg91_from_settings():
    built = create_customer_summary_delivery_provider(msg91_settings())

    assert isinstance(built, Msg91DeliveryProvider)
    assert built.supported_channels == frozenset({MessagingChannel.SMS})


def test_the_msg91_service_fits_dlt_templates():
    msg91 = Msg91(accepted())
    service = build_customer_summary_delivery_service(
        msg91_settings(), provider=provider(msg91)
    )

    delivery = service.send_summary_to_customer(summary(), contact())

    assert delivery.status is DeliveryStatus.SENT
    assert msg91.payloads[0]["template_id"] == "tpl-full"


def test_production_refuses_msg91_with_a_value_missing():
    complete = msg91_settings(customer_summary_enabled=True)
    assert not [p for p in configuration_problems(complete) if "MSG91" in p or "SMS_" in p]

    problems = configuration_problems(
        msg91_settings(
            customer_summary_enabled=True,
            msg91_auth_key="",
            msg91_template_id_concern="replace-with-msg91-template-id",
            customer_summary_sms_sender_id="ACME",
            sms_brand_name="",
        )
    )

    assert any("MSG91_AUTH_KEY" in p for p in problems)
    assert any("MSG91_TEMPLATE_ID_CONCERN" in p for p in problems)
    assert any("SMS_BRAND_NAME" in p for p in problems)
    assert any("6-letter DLT header" in p for p in problems)
    assert not any("MSG91_TEMPLATE_ID_FULL" in p for p in problems)


# ---- Through the delivery service ----

def delivery_service(msg91: Msg91):
    repository = InMemoryCustomerSummaryDeliveryRepository()
    service = CustomerSummaryDeliveryService(
        provider=provider(msg91),
        message_service=CustomerSummaryMessageService(
            sms_templates=DltSmsTemplates("Acme Motors")
        ),
        repository=repository,
    )
    return service, repository


def test_the_filled_template_is_recorded_as_the_message_sent():
    msg91 = Msg91(accepted("req-9"))
    service, _ = delivery_service(msg91)

    delivery = service.send_summary_to_customer(summary(), contact())

    assert delivery.status is DeliveryStatus.SENT
    assert delivery.provider_message_id == "req-9"
    assert delivery.provider == "Msg91DeliveryProvider"
    assert delivery.message == fitted().text
    assert "Your concern: Late car delivery." in delivery.message


def test_a_refused_sms_is_recorded_as_failed():
    service, _ = delivery_service(
        Msg91(httpx.Response(200, json={"type": "error", "message": "DLT mismatch"}))
    )

    delivery = service.send_summary_to_customer(summary(), contact())

    assert delivery.status is DeliveryStatus.FAILED
    assert "DLT mismatch" in delivery.last_error


def test_no_consent_means_msg91_is_never_called():
    msg91 = Msg91()
    service, _ = delivery_service(msg91)

    delivery = service.send_summary_to_customer(
        summary(), contact(consent_status=ConsentStatus.REVOKED)
    )

    assert delivery.status is DeliveryStatus.REJECTED
    assert msg91.requests == []
