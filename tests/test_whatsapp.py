import json

import pytest
import responses
from django.urls import reverse
from responses import matchers

from apps.notifications.channels.whatsapp import WhatsAppChannel
from apps.notifications.models import Template, WaStatus
from apps.notifications.rendering import RenderedMessage, render_template

# BE-08: the Meta template lifecycle. Plain-text mode is covered in test_whatsapp_text_mode.py.
pytestmark = pytest.mark.usefixtures("template_mode")

GRAPH = "https://graph.facebook.com/v23.0"
TEMPLATES_URL = f"{GRAPH}/waba-1/message_templates"
MESSAGES_URL = f"{GRAPH}/phone-1/messages"


@pytest.fixture(autouse=True)
def meta_settings(settings):
    settings.WHATSAPP_ACCESS_TOKEN = "meta-secret-token"
    settings.WHATSAPP_PHONE_NUMBER_ID = "phone-1"
    settings.WHATSAPP_BUSINESS_ACCOUNT_ID = "waba-1"
    settings.WHATSAPP_API_VERSION = "v23.0"


@pytest.fixture
def wa_template(seeded_triggers):
    return Template.objects.create(
        trigger=seeded_triggers["login"],
        channel="whatsapp",
        body="Hi {{first_name}}, welcome back to {{site_name}}! Enjoy your visit.",
        sample_values={"first_name": "Asha"},
        wa_status=WaStatus.DRAFT,
        wa_name="login_whatsapp_v1",
    )


def submit_url(tpl):
    return reverse("notifications-admin:template-whatsapp-submit", args=[tpl.pk])


def sync_url(tpl):
    return reverse("notifications-admin:template-whatsapp-sync", args=[tpl.pk])


@responses.activate
@pytest.mark.django_db
def test_submit_payload_positional_and_examples(admin_client, wa_template):
    responses.post(TEMPLATES_URL, json={"id": "tpl-1", "status": "PENDING", "category": "UTILITY"})
    response = admin_client.post(submit_url(wa_template))
    assert response.status_code == 200, response.json()

    call = responses.calls[0].request
    assert call.headers["Authorization"] == "Bearer meta-secret-token"
    payload = json.loads(call.body)
    assert payload == {
        "name": "login_whatsapp_v1",
        "language": "en_US",
        "category": "UTILITY",
        "components": [
            {
                "type": "BODY",
                "text": "Hi {{1}}, welcome back to {{2}}! Enjoy your visit.",
                "example": {"body_text": [["Asha", "StarClinch Demo"]]},
            }
        ],
    }


@responses.activate
@pytest.mark.django_db
def test_submit_saves_id_and_mapping(admin_client, wa_template):
    responses.post(TEMPLATES_URL, json={"id": "tpl-1", "status": "PENDING", "category": "UTILITY"})
    body = admin_client.post(submit_url(wa_template)).json()
    assert body["wa_status"] == "PENDING"
    assert body["variable_mapping"] == {"1": "first_name", "2": "site_name"}
    wa_template.refresh_from_db()
    assert wa_template.wa_template_id == "tpl-1"
    assert wa_template.wa_last_synced_at is not None


@responses.activate
@pytest.mark.django_db
def test_submit_without_variables_omits_example(admin_client, wa_template):
    wa_template.body = "Welcome back! We are happy to see you again."
    wa_template.save()
    responses.post(TEMPLATES_URL, json={"id": "tpl-2", "status": "PENDING"})
    assert admin_client.post(submit_url(wa_template)).status_code == 200
    payload = json.loads(responses.calls[0].request.body)
    assert "example" not in payload["components"][0]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "body",
    [
        "Welcome back to our site, {{first_name}}",
        "{{first_name}}, welcome back to our site",
        "Hi {{first_name}} {{last_name}} {{site_name}}",
    ],
)
def test_variable_at_edge_rejected(admin_client, wa_template, body):
    wa_template.body = body
    wa_template.save()
    response = admin_client.post(submit_url(wa_template))
    assert response.status_code == 400
    assert response.json()["errors"]["body"]


@responses.activate
@pytest.mark.django_db
def test_submit_meta_error_is_502(admin_client, wa_template):
    responses.post(
        TEMPLATES_URL,
        json={"error": {"message": "Invalid OAuth access token.", "code": 190}},
        status=401,
    )
    response = admin_client.post(submit_url(wa_template))
    assert response.status_code == 502
    assert response.json()["code"] == "provider_error"
    assert "token expired" in response.json()["detail"]
    assert "meta-secret-token" not in response.json()["detail"]


@pytest.mark.django_db
def test_submit_not_allowed_when_approved(admin_client, wa_template):
    Template.objects.filter(pk=wa_template.pk).update(wa_status=WaStatus.APPROVED)
    assert admin_client.post(submit_url(wa_template)).status_code == 409


@responses.activate
@pytest.mark.django_db
def test_sync_updates_status_and_reason(admin_client, wa_template):
    Template.objects.filter(pk=wa_template.pk).update(
        wa_status=WaStatus.PENDING, wa_template_id="tpl-1"
    )
    responses.get(
        f"{GRAPH}/tpl-1",
        json={
            "name": "login_whatsapp_v1",
            "status": "REJECTED",
            "rejected_reason": "INVALID_FORMAT",
        },
        match=[matchers.query_param_matcher({"fields": "name,status,category,rejected_reason"})],
    )
    body = admin_client.post(sync_url(wa_template)).json()
    assert body["wa_status"] == "REJECTED"
    assert body["wa_rejection_reason"] == "INVALID_FORMAT"

    responses.replace(
        responses.GET, f"{GRAPH}/tpl-1", json={"status": "APPROVED", "rejected_reason": "NONE"}
    )
    body = admin_client.post(sync_url(wa_template)).json()
    assert body["wa_status"] == "APPROVED" and body["is_ready"] is True
    assert body["wa_rejection_reason"] is None


@responses.activate
@pytest.mark.django_db
def test_resubmit_after_edit_creates_v2_and_deletes_v1(admin_client, wa_template):
    Template.objects.filter(pk=wa_template.pk).update(
        wa_status=WaStatus.APPROVED, wa_template_id="tpl-1"
    )
    admin_client.patch(
        reverse("notifications-admin:template-detail", args=[wa_template.pk]),
        {"body": "Hello {{first_name}}, nice to have you back. Enjoy!"},
        format="json",
    )
    responses.post(TEMPLATES_URL, json={"id": "tpl-2", "status": "PENDING"})
    responses.delete(
        TEMPLATES_URL,
        json={"success": True},
        match=[matchers.query_param_matcher({"name": "login_whatsapp_v1"})],
    )
    body = admin_client.post(submit_url(wa_template)).json()
    assert body["wa_name"] == "login_whatsapp_v2"
    assert json.loads(responses.calls[0].request.body)["name"] == "login_whatsapp_v2"
    assert responses.calls[1].request.method == "DELETE"


@responses.activate
@pytest.mark.django_db
def test_resubmit_rejected_bumps_version(admin_client, wa_template):
    Template.objects.filter(pk=wa_template.pk).update(
        wa_status=WaStatus.REJECTED, wa_template_id="tpl-1"
    )
    responses.post(TEMPLATES_URL, json={"id": "tpl-2", "status": "PENDING"})
    responses.delete(TEMPLATES_URL, json={"success": True})
    body = admin_client.post(submit_url(wa_template)).json()
    assert body["wa_name"] == "login_whatsapp_v2" and body["wa_version"] == 2


@responses.activate
@pytest.mark.django_db
def test_delete_template_deletes_on_meta(admin_client, wa_template):
    Template.objects.filter(pk=wa_template.pk).update(
        wa_status=WaStatus.APPROVED, wa_template_id="tpl-1"
    )
    responses.delete(TEMPLATES_URL, status=500)
    responses.delete(TEMPLATES_URL, status=500)
    url = reverse("notifications-admin:template-detail", args=[wa_template.pk])
    assert admin_client.delete(url).status_code == 204  # Meta failure doesn't block
    assert not Template.objects.filter(pk=wa_template.pk).exists()


@responses.activate
@pytest.mark.django_db
def test_matrix_auto_syncs_pending(admin_client, wa_template):
    Template.objects.filter(pk=wa_template.pk).update(
        wa_status=WaStatus.PENDING, wa_template_id="tpl-1", wa_last_synced_at=None
    )
    responses.get(f"{GRAPH}/tpl-1", json={"status": "APPROVED"})
    data = admin_client.get(reverse("notifications-admin:matrix")).json()
    assert data["rows"][0]["cells"]["whatsapp"]["wa_status"] == "APPROVED"


# ----------------------------------------------------------------------------- sending


def test_recipient_digits_only(user):
    assert WhatsAppChannel().recipient_for(user) == "919876543210"
    user.phone_number = ""
    assert WhatsAppChannel().recipient_for(user) is None


@responses.activate
@pytest.mark.django_db
def test_send_parameters_follow_mapping(wa_template):
    wa_template.variable_mapping = {"1": "site_name", "2": "first_name"}  # stored at submit
    message = render_template(wa_template, {"first_name": "Asha", "site_name": "SC"})
    responses.post(MESSAGES_URL, json={"messages": [{"id": "wamid.1"}]})

    result = WhatsAppChannel().send("+919876543210", message, tag="login")
    assert result.ok and result.provider_message_id == "wamid.1"
    payload = json.loads(responses.calls[0].request.body)
    assert payload["to"] == "919876543210"
    assert payload["template"]["name"] == "login_whatsapp_v1"
    assert payload["template"]["components"][0]["parameters"] == [
        {"type": "text", "text": "SC"},
        {"type": "text", "text": "Asha"},
    ]


@responses.activate
def test_send_without_variables_omits_components():
    responses.post(MESSAGES_URL, json={"messages": [{"id": "wamid.2"}]})
    message = RenderedMessage(body="Hello", wa_name="hello_world", wa_language="en_US")
    assert WhatsAppChannel().send("91999", message, tag="t").ok
    assert "components" not in json.loads(responses.calls[0].request.body)["template"]


@responses.activate
@pytest.mark.parametrize(
    ("code", "text"),
    [(190, "token expired"), (131030, "test recipient list"), (132000, "resubmit")],
)
def test_error_codes_friendly_message(code, text):
    responses.post(MESSAGES_URL, json={"error": {"message": "x", "code": code}}, status=400)
    message = RenderedMessage(body="Hi", wa_name="n", wa_language="en_US")
    result = WhatsAppChannel().send("91999", message, tag="t")
    assert not result.ok and text in result.error


def test_send_not_configured(settings):
    settings.WHATSAPP_ACCESS_TOKEN = ""
    result = WhatsAppChannel().send("91999", RenderedMessage(wa_name="n"), tag="t")
    assert not result.ok and "not configured" in result.error
