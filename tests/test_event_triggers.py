"""End-to-end: website actions fire triggers and every channel is delivered (mocked)."""

from unittest import mock

import pytest
from django.urls import reverse

from apps.notifications.models import NotificationLog

PASSWORD = "S3cure-pass!"


def login(client, user):
    return client.post(reverse("auth:login"), {"email": user.email, "password": PASSWORD})


def statuses(key):
    return {log.channel: log.status for log in NotificationLog.objects.filter(trigger_key=key)}


@pytest.mark.django_db
def test_login_fires_trigger_once(
    api_client, user, full_matrix, mock_providers, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        assert login(api_client, user).status_code == 200
    assert statuses("login") == {"whatsapp": "sent", "email": "sent", "webpush": "sent"}
    assert NotificationLog.objects.filter(trigger_key="login").count() == 3


@pytest.mark.django_db
def test_logout_sends_different_set_once(
    api_client, user, full_matrix, mock_providers, django_capture_on_commit_callbacks
):
    tokens = login(api_client, user).json()
    api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access']}")
    with django_capture_on_commit_callbacks(execute=True):
        for _ in range(2):  # double click
            api_client.post(reverse("auth:logout"), {"refresh": tokens["refresh"]})
    assert statuses("logout") == {"whatsapp": "sent", "email": "sent", "webpush": "sent"}
    assert NotificationLog.objects.filter(trigger_key="logout").count() == 3
    logout_email = NotificationLog.objects.get(trigger_key="logout", channel="email")
    assert logout_email.rendered["subject"] == "You have logged out"


@pytest.mark.django_db
def test_password_reset_email_has_link(
    api_client, user, seeded_triggers, mock_providers, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        api_client.post(reverse("auth:password-reset"), {"email": user.email})
    email = NotificationLog.objects.get(trigger_key="password_reset", channel="email")
    assert email.status == "sent"
    assert "/reset-password?uid=" in email.rendered["body"]
    assert 'href="http' in email.rendered["body_html"]


@pytest.mark.django_db
def test_order_fires_with_order_context(
    user_client, user, full_matrix, mock_providers, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        response = user_client.post(
            reverse("shop:orders"), {"item": "Live Band", "amount": "25000"}
        )
    assert response.status_code == 201
    order_id = response.json()["id"]
    email = NotificationLog.objects.get(trigger_key="order_placed", channel="email")
    assert email.rendered["subject"] == f"Order #{order_id} confirmed"
    assert "Live Band" in email.rendered["body"] and "₹25,000" in email.rendered["body"]
    assert statuses("order_placed")["webpush"] == "sent"

    listed = user_client.get(reverse("shop:orders")).json()
    assert listed["results"][0]["id"] == order_id


@pytest.mark.django_db
def test_order_validation(user_client, seeded_triggers):
    response = user_client.post(reverse("shop:orders"), {"item": "", "amount": "0"})
    assert response.status_code == 400
    assert {"item", "amount"} <= set(response.json()["errors"])


@pytest.mark.django_db
def test_login_succeeds_when_provider_down(
    api_client, user, full_matrix, mock_providers, django_capture_on_commit_callbacks
):
    with (
        mock.patch(
            "apps.notifications.channels.base.requests.request", side_effect=OSError("down")
        ),
        django_capture_on_commit_callbacks(execute=True),
    ):
        assert login(api_client, user).status_code == 200
    assert set(statuses("login").values()) == {"failed"}


@pytest.mark.django_db
def test_shop_requires_auth(api_client):
    assert api_client.post(reverse("shop:orders"), {}).status_code == 401
