import json

import pytest
import responses

from apps.notifications.channels.webpush import (
    NO_SUBSCRIBER,
    ONESIGNAL_URL,
    WebPushChannel,
    subscription_recipient,
)
from apps.notifications.rendering import RenderedMessage

MESSAGE = RenderedMessage(title="Welcome back!", body="Hi Asha", url="https://front.example/shop")


@pytest.fixture(autouse=True)
def onesignal(settings):
    settings.ONESIGNAL_APP_ID = "app-1"
    settings.ONESIGNAL_REST_API_KEY = "os-secret-key"
    settings.FRONTEND_URL = "https://front.example"


@responses.activate
def test_payload_external_id_web_only():
    responses.post(ONESIGNAL_URL, json={"id": "notif-1"})
    result = WebPushChannel().send("user_42", MESSAGE, tag="login")
    assert result.ok and result.provider_message_id == "notif-1"

    call = responses.calls[0].request
    assert call.headers["Authorization"] == "Key os-secret-key"
    payload = json.loads(call.body)
    assert payload["app_id"] == "app-1"
    assert payload["include_aliases"] == {"external_id": ["user_42"]}
    assert "include_subscription_ids" not in payload
    assert payload["headings"] == {"en": "Welcome back!"}
    assert payload["contents"] == {"en": "Hi Asha"}
    assert payload["web_url"] == "https://front.example/shop"
    assert payload["chrome_web_icon"] == "https://front.example/icon-192.png"
    assert payload["isAnyWeb"] is True
    assert payload["isIos"] is False and payload["isAndroid"] is False


@responses.activate
def test_payload_subscription_id_for_test():
    responses.post(ONESIGNAL_URL, json={"id": "notif-2"})
    WebPushChannel().send(subscription_recipient("sub-abc"), MESSAGE, tag="login")
    payload = json.loads(responses.calls[0].request.body)
    assert payload["include_subscription_ids"] == ["sub-abc"]
    assert "include_aliases" not in payload


@responses.activate
@pytest.mark.parametrize(
    "body",
    [
        {"id": "", "errors": ["All included players are not subscribed"]},
        {"id": "", "errors": {"invalid_aliases": {"external_id": ["42"]}}},
        {"id": ""},
    ],
)
def test_no_subscribers_is_failure(body):
    responses.post(ONESIGNAL_URL, json=body)
    result = WebPushChannel().send("user_42", MESSAGE, tag="login")
    assert not result.ok and result.error == NO_SUBSCRIBER


@responses.activate
def test_auth_error_message():
    responses.post(ONESIGNAL_URL, json={"errors": ["Access denied"]}, status=403)
    result = WebPushChannel().send("user_42", MESSAGE, tag="login")
    assert not result.ok and result.error == "OneSignal REST API key invalid."
    assert "os-secret-key" not in json.dumps(result.raw)


def test_not_configured(settings):
    settings.ONESIGNAL_REST_API_KEY = ""
    assert "not configured" in WebPushChannel().send("42", MESSAGE, tag="t").error


@pytest.mark.django_db
def test_recipient_is_namespaced_external_id(user):
    assert WebPushChannel().recipient_for(user) == f"user_{user.pk}"
