"""CR-01: WhatsApp as plain text messages (default WHATSAPP_SEND_MODE=text)."""

import json

import pytest
import responses
from django.urls import reverse

from apps.notifications.channels.whatsapp import WhatsAppChannel
from apps.notifications.dispatcher import fire_trigger
from apps.notifications.meta import WINDOW_CLOSED_TEXT_MODE
from apps.notifications.models import NotificationLog, Template, WaStatus
from apps.notifications.rendering import RenderedMessage, render_template

MESSAGES_URL = "https://graph.facebook.com/v23.0/phone-1/messages"


@pytest.fixture
def whatsapp_configured(settings):
    settings.WHATSAPP_ACCESS_TOKEN = "meta-token"
    settings.WHATSAPP_PHONE_NUMBER_ID = "phone-1"
    settings.WHATSAPP_API_VERSION = "v23.0"


@pytest.fixture
def draft_matrix(full_matrix):
    """Every login/logout cell enabled, but WhatsApp never submitted to Meta."""
    Template.objects.filter(channel="whatsapp").update(wa_status=WaStatus.DRAFT, wa_template_id="")
    return full_matrix


def test_default_mode_is_text(settings):
    assert settings.WHATSAPP_SEND_MODE == "text"


@responses.activate
def test_text_payload(whatsapp_configured):
    responses.post(MESSAGES_URL, json={"messages": [{"id": "wamid.text"}]})
    message = RenderedMessage(body="Hi Asha, welcome back to StarClinch Demo!")
    result = WhatsAppChannel().send("+91 98765-43210", message, tag="login")

    assert result.ok and result.provider_message_id == "wamid.text"
    payload = json.loads(responses.calls[0].request.body)
    assert payload == {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": "919876543210",
        "type": "text",
        "text": {"preview_url": False, "body": "Hi Asha, welcome back to StarClinch Demo!"},
    }
    assert "template" not in payload


def test_empty_body_is_not_sent(whatsapp_configured):
    result = WhatsAppChannel().send("919876543210", RenderedMessage(body="  "), tag="t")
    assert not result.ok and result.error == "Message is empty."


@responses.activate
def test_131047_text_mode_message(whatsapp_configured):
    responses.post(
        MESSAGES_URL,
        status=400,
        json={"error": {"code": 131047, "message": "Re-engagement message"}},
    )
    result = WhatsAppChannel().send("919876543210", RenderedMessage(body="Hi"), tag="t")
    assert not result.ok
    assert result.error == WINDOW_CLOSED_TEXT_MODE


@responses.activate
def test_131047_template_mode_keeps_template_hint(whatsapp_configured, template_mode):
    responses.post(MESSAGES_URL, status=400, json={"error": {"code": 131047, "message": "x"}})
    message = RenderedMessage(body="Hi", wa_name="login_whatsapp_v1", wa_language="en_US")
    result = WhatsAppChannel().send("919876543210", message, tag="t")
    assert "approved template" in result.error


@pytest.mark.django_db
def test_whatsapp_text_render(seeded_triggers):
    tpl = Template(
        trigger=seeded_triggers["login"],
        channel="whatsapp",
        body="Hi {{first_name}}, welcome back to {{site_name}}!",
    )
    rendered = render_template(tpl, {"first_name": "Asha", "site_name": "StarClinch Demo"})
    assert rendered.as_dict() == {"body": "Hi Asha, welcome back to StarClinch Demo!"}


@pytest.mark.django_db
def test_draft_template_is_ready_in_text_mode_only(draft_matrix, settings):
    tpl = Template.objects.get(trigger__key="login", channel="whatsapp")
    assert tpl.wa_status == WaStatus.DRAFT
    assert tpl.is_ready is True
    settings.WHATSAPP_SEND_MODE = "template"
    assert tpl.is_ready is False


@pytest.mark.django_db
def test_whatsapp_draft_sends_in_text_mode(
    draft_matrix, user, mock_providers, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        log_ids = fire_trigger("login", user, {"event_time": "23 Dec 2026, 10:30"})
    log = NotificationLog.objects.get(pk__in=log_ids, channel="whatsapp")
    assert log.status == NotificationLog.Status.SENT, log.error
    assert log.skip_reason in ("", None)
    assert log.provider_message_id == "wamid.1"
    assert "Asha" in log.rendered["body"]

    whatsapp_calls = [c for c in mock_providers.calls if "graph.facebook.com" in c.request.url]
    payload = json.loads(whatsapp_calls[0].request.body)
    assert payload["type"] == "text" and "{{" not in payload["text"]["body"]


@pytest.mark.django_db
def test_not_approved_only_in_template_mode(
    draft_matrix, user, mock_providers, django_capture_on_commit_callbacks, template_mode
):
    with django_capture_on_commit_callbacks(execute=True):
        log_ids = fire_trigger("login", user)
    log = NotificationLog.objects.get(pk__in=log_ids, channel="whatsapp")
    assert log.status == NotificationLog.Status.SKIPPED
    assert log.skip_reason == "not_approved"


@pytest.mark.django_db
def test_whatsapp_test_send_without_approval(admin_client, draft_matrix, mock_providers):
    tpl = Template.objects.get(trigger__key="login", channel="whatsapp")
    url = reverse("notifications-admin:template-test", args=[tpl.pk])
    response = admin_client.post(url, {}, format="json")
    assert response.status_code == 200, response.json()
    assert response.json()["status"] == "sent"
    assert "{{" not in response.json()["rendered"]["body"]


@pytest.mark.django_db
def test_whatsapp_test_send_409_in_template_mode(
    admin_client, draft_matrix, mock_providers, template_mode
):
    tpl = Template.objects.get(trigger__key="login", channel="whatsapp")
    url = reverse("notifications-admin:template-test", args=[tpl.pk])
    response = admin_client.post(url, {}, format="json")
    assert response.status_code == 409
    assert response.json()["code"] == "whatsapp_not_approved"


@pytest.mark.django_db
def test_edit_whatsapp_text_mode_keeps_version(admin_client, full_matrix):
    tpl = Template.objects.get(trigger__key="login", channel="whatsapp")
    assert tpl.wa_status == WaStatus.APPROVED
    url = reverse("notifications-admin:template-detail", args=[tpl.pk])
    response = admin_client.patch(
        url, {"body": "Hi {{first_name}}, you just signed in. See you soon!"}, format="json"
    )
    assert response.status_code == 200, response.json()
    tpl.refresh_from_db()
    assert tpl.wa_version == 1
    assert tpl.wa_status == WaStatus.APPROVED  # untouched: approval isn't used in text mode
    assert tpl.body.startswith("Hi {{first_name}}, you just signed in")


@pytest.mark.django_db
@pytest.mark.parametrize("action", ["template-whatsapp-submit", "template-whatsapp-sync"])
def test_submit_sync_409_in_text_mode(admin_client, draft_matrix, action):
    tpl = Template.objects.get(trigger__key="login", channel="whatsapp")
    response = admin_client.post(reverse(f"notifications-admin:{action}", args=[tpl.pk]))
    assert response.status_code == 409
    assert response.json()["code"] == "whatsapp_text_mode"


@pytest.mark.django_db
def test_matrix_reports_whatsapp_mode(admin_client, draft_matrix, settings):
    url = reverse("notifications-admin:matrix")
    data = admin_client.get(url).json()
    assert data["whatsapp_mode"] == "text"
    login = next(row for row in data["rows"] if row["trigger"]["key"] == "login")
    assert login["cells"]["whatsapp"]["is_ready"] is True

    settings.WHATSAPP_SEND_MODE = "template"
    assert admin_client.get(url).json()["whatsapp_mode"] == "template"


@pytest.mark.django_db
def test_preview_has_no_meta_fields_in_text_mode(admin_client, draft_matrix):
    tpl = Template.objects.get(trigger__key="login", channel="whatsapp")
    data = admin_client.post(
        reverse("notifications-admin:template-preview", args=[tpl.pk]), {}, format="json"
    ).json()
    assert "{{" not in data["rendered"]["body"]
    assert "variable_mapping" not in data and "meta_body" not in data
