import pytest
from django.urls import reverse

from apps.core.masking import mask_recipient
from apps.notifications.models import NotificationLog, Template, WaStatus


def send_url(tpl):
    return reverse("notifications-admin:template-test", args=[tpl.pk])


def cell(key, channel):
    return Template.objects.get(trigger__key=key, channel=channel)


@pytest.mark.django_db
def test_test_send_uses_admin_defaults(admin_client, admin_user, full_matrix, mock_providers):
    response = admin_client.post(send_url(cell("login", "email")), {}, format="json")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "sent" and body["provider_message_id"] == "pm-1"
    assert body["recipient"] == "a***@example.com"
    assert body["rendered"]["subject"] == "You logged in successfully"
    # The admin's own values, not the registry samples ("Asha", a fixed time)
    assert "Hi Admin" in body["rendered"]["body"]
    assert "Asha" not in body["rendered"]["body"]
    assert "22 Dec 2026, 10:30" not in body["rendered"]["body"]

    log = NotificationLog.objects.get(pk=body["log_id"])
    assert log.recipient == admin_user.email

    wa = admin_client.post(send_url(cell("login", "whatsapp")), {}, format="json").json()
    assert wa["status"] == "sent" and wa["recipient"] == "+91******1111"


@pytest.mark.django_db
def test_override_recipient_and_context(admin_client, full_matrix, mock_providers):
    body = admin_client.post(
        send_url(cell("login", "email")),
        {"to": "other@example.com", "context": {"first_name": "Test"}},
        format="json",
    ).json()
    assert NotificationLog.objects.get(pk=body["log_id"]).recipient == "other@example.com"
    assert "Hi Test" in body["rendered"]["body"]

    bad = admin_client.post(send_url(cell("login", "email")), {"to": "nope"}, format="json")
    assert bad.status_code == 400 and "to" in bad.json()["errors"]

    wa = admin_client.post(
        send_url(cell("login", "whatsapp")), {"to": "+919800000001"}, format="json"
    ).json()
    assert NotificationLog.objects.get(pk=wa["log_id"]).recipient == "919800000001"


@pytest.mark.django_db
def test_webpush_targets_this_browser(admin_client, admin_user, full_matrix, mock_providers):
    tpl = cell("login", "webpush")
    body = admin_client.post(send_url(tpl), {}, format="json").json()
    assert NotificationLog.objects.get(pk=body["log_id"]).recipient == f"user_{admin_user.pk}"

    admin_user.push_subscription_id = "sub-123456789"
    admin_user.save()
    body = admin_client.post(send_url(tpl), {}, format="json").json()
    assert NotificationLog.objects.get(pk=body["log_id"]).recipient == "sub:sub-123456789"
    assert body["recipient"] == "browser …456789"


@pytest.mark.django_db
@pytest.mark.usefixtures("template_mode")
def test_whatsapp_requires_approved(admin_client, full_matrix):
    tpl = cell("login", "whatsapp")
    Template.objects.filter(pk=tpl.pk).update(wa_status=WaStatus.PENDING)
    response = admin_client.post(send_url(tpl), {}, format="json")
    assert response.status_code == 409
    assert response.json()["code"] == "whatsapp_not_approved"


@pytest.mark.django_db
def test_whatsapp_needs_admin_phone(admin_client, admin_user, full_matrix):
    admin_user.phone_number = ""
    admin_user.save()
    response = admin_client.post(send_url(cell("login", "whatsapp")), {}, format="json")
    assert response.status_code == 400
    assert "Profile" in response.json()["errors"]["to"][0]


@pytest.mark.django_db
def test_ignores_toggle(admin_client, full_matrix, mock_providers):
    tpl = cell("login", "email")
    Template.objects.filter(pk=tpl.pk).update(is_enabled=False)
    full_matrix["login"].is_active = False
    full_matrix["login"].save()
    assert admin_client.post(send_url(tpl), {}, format="json").json()["status"] == "sent"


@pytest.mark.django_db
def test_failed_provider_returns_200_failed(admin_client, full_matrix, mock_providers):
    from apps.notifications.channels.email import POSTMARK_URL

    mock_providers.replace(
        "POST", POSTMARK_URL, json={"ErrorCode": 10, "Message": "Bad token"}, status=401
    )
    response = admin_client.post(send_url(cell("login", "email")), {}, format="json")
    assert response.status_code == 200
    assert response.json()["status"] == "failed"
    assert response.json()["error"] == "Postmark 10: Bad token"


@pytest.mark.django_db
def test_log_marked_is_test_and_shows_in_matrix(admin_client, full_matrix, mock_providers):
    body = admin_client.post(send_url(cell("login", "email")), {}, format="json").json()
    log = NotificationLog.objects.get(pk=body["log_id"])
    assert log.is_test and log.source == "test"

    matrix = admin_client.get(reverse("notifications-admin:matrix")).json()
    last = matrix["rows"][0]["cells"]["email"]["last_test"]
    assert last["status"] == "sent" and last["error"] is None
    assert matrix["rows"][0]["cells"]["webpush"]["last_test"] is None


@pytest.mark.django_db
def test_throttle(admin_client, full_matrix, mock_providers):
    url = send_url(cell("login", "email"))
    codes = [admin_client.post(url, {}, format="json").status_code for _ in range(11)]
    assert codes[:10] == [200] * 10
    assert codes[10] == 429


@pytest.mark.parametrize(
    ("value", "channel", "masked"),
    [
        ("asha@example.com", "email", "a***@example.com"),
        ("919876543210", "whatsapp", "+91******3210"),
        ("user_42", "webpush", "user #42"),
        ("42", "webpush", "user #42"),  # logs written before the user_ prefix
        ("", "email", ""),
    ],
)
def test_masking(value, channel, masked):
    assert mask_recipient(value, channel) == masked
