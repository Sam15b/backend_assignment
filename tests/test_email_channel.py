import json

import pytest
import requests
import responses

from apps.notifications.channels.email import (
    BREVO_URL,
    POSTMARK_URL,
    BrevoEmailChannel,
    ConsoleEmailChannel,
    PostmarkEmailChannel,
    get_email_channel,
)
from apps.notifications.rendering import RenderedMessage

MESSAGE = RenderedMessage(subject="Hi", body="Hello Asha", body_html="<p>Hello Asha</p>")


@pytest.fixture
def postmark(settings):
    settings.EMAIL_PROVIDER = "postmark"
    settings.POSTMARKAPP_TOKEN = "pm-secret-token"
    settings.POSTMARK_FROM_EMAIL = "sender@example.com"
    return PostmarkEmailChannel()


@pytest.fixture
def brevo(settings):
    settings.BREVO_API_KEY = "brevo-secret-key"
    settings.BREVO_FROM_EMAIL = "sender@example.com"
    return BrevoEmailChannel()


def test_provider_selection(settings):
    settings.EMAIL_PROVIDER = "brevo"
    assert isinstance(get_email_channel(), BrevoEmailChannel)
    settings.EMAIL_PROVIDER = "console"
    assert isinstance(get_email_channel(), ConsoleEmailChannel)
    settings.EMAIL_PROVIDER = "carrier-pigeon"
    with pytest.raises(ValueError):
        get_email_channel()


def test_console_send_ok():
    result = ConsoleEmailChannel().send("a@example.com", MESSAGE, tag="login")
    assert result.ok and result.provider_message_id.startswith("console-")


@responses.activate
def test_postmark_success_parses_message_id(postmark):
    responses.post(POSTMARK_URL, json={"ErrorCode": 0, "MessageID": "pm-123"}, status=200)
    result = postmark.send("asha@example.com", MESSAGE, tag="login")
    assert result.ok and result.provider_message_id == "pm-123"

    call = responses.calls[0].request
    assert call.headers["X-Postmark-Server-Token"] == "pm-secret-token"
    body = json.loads(call.body)
    assert body["To"] == "asha@example.com"
    assert body["Subject"] == "Hi"
    assert body["TextBody"] == "Hello Asha"
    assert body["Tag"] == "login"
    assert body["MessageStream"] == "outbound"
    assert "<p>Hello Asha</p>" in body["HtmlBody"] and "<html" in body["HtmlBody"]


@responses.activate
def test_postmark_error_code_maps_to_failure(postmark):
    responses.post(
        POSTMARK_URL,
        json={"ErrorCode": 10, "Message": "Bad or missing Server API token"},
        status=401,
    )
    result = postmark.send("asha@example.com", MESSAGE, tag="login")
    assert not result.ok
    assert result.error == "Postmark 10: Bad or missing Server API token"
    assert len(responses.calls) == 1  # 4xx never retried


@responses.activate
def test_timeout_retry_once(postmark):
    responses.post(POSTMARK_URL, body=requests.Timeout())
    responses.post(POSTMARK_URL, json={"ErrorCode": 0, "MessageID": "pm-2"}, status=200)
    result = postmark.send("asha@example.com", MESSAGE, tag="login")
    assert result.ok and len(responses.calls) == 2


@responses.activate
def test_5xx_twice_fails(postmark):
    responses.post(POSTMARK_URL, json={}, status=503)
    responses.post(POSTMARK_URL, json={}, status=503)
    result = postmark.send("asha@example.com", MESSAGE, tag="login")
    assert not result.ok and len(responses.calls) == 2


@responses.activate
def test_network_failure_is_result_not_exception(postmark):
    responses.post(POSTMARK_URL, body=requests.ConnectionError())
    responses.post(POSTMARK_URL, body=requests.ConnectionError())
    result = postmark.send("asha@example.com", MESSAGE, tag="login")
    assert not result.ok and "network" in result.error


def test_postmark_not_configured(settings):
    settings.POSTMARKAPP_TOKEN = ""
    result = PostmarkEmailChannel().send("a@example.com", MESSAGE, tag="t")
    assert not result.ok and "not configured" in result.error


@responses.activate
def test_brevo_payload_shape(brevo):
    responses.post(BREVO_URL, json={"messageId": "<brevo-1@smtp>"}, status=201)
    result = brevo.send("asha@example.com", MESSAGE, tag="logout")
    assert result.ok and result.provider_message_id == "<brevo-1@smtp>"
    call = responses.calls[0].request
    assert call.headers["api-key"] == "brevo-secret-key"
    body = json.loads(call.body)
    assert body["to"] == [{"email": "asha@example.com"}]
    assert body["sender"]["email"] == "sender@example.com"
    assert body["tags"] == ["logout"]
    assert body["textContent"] == "Hello Asha"


@responses.activate
def test_token_not_in_raw(postmark):
    responses.post(POSTMARK_URL, json={"ErrorCode": 0, "MessageID": "pm-1"}, status=200)
    result = postmark.send("asha@example.com", MESSAGE, tag="login")
    assert "pm-secret-token" not in json.dumps(result.raw)
    assert "pm-secret-token" not in result.error
