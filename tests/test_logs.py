from datetime import timedelta

import pytest
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from apps.notifications.models import NotificationLog

URL = reverse("notifications-admin:logs")


@pytest.fixture
def logs(seeded_triggers, user, admin_user):
    login = seeded_triggers["login"]
    make = NotificationLog.objects.create
    return [
        make(
            trigger=login,
            trigger_key="login",
            channel="email",
            user=user,
            recipient="asha@example.com",
            status="sent",
            provider_message_id="pm-1",
        ),
        make(
            trigger=login,
            trigger_key="login",
            channel="whatsapp",
            user=user,
            recipient="919876543210",
            status="failed",
            error="Add this number to the list",
        ),
        make(
            trigger=login,
            trigger_key="login",
            channel="webpush",
            user=user,
            status="skipped",
            skip_reason="template_disabled",
        ),
        make(
            trigger=seeded_triggers["logout"],
            trigger_key="logout",
            channel="email",
            user=admin_user,
            recipient="admin@example.com",
            status="sent",
            is_test=True,
            source="test",
        ),
    ]


@pytest.mark.django_db
def test_list_newest_first_and_shape(admin_client, logs):
    data = admin_client.get(URL).json()
    assert data["count"] == 4
    first = data["results"][0]
    assert first["trigger_key"] == "logout" and first["trigger_name"] == "Logout"
    assert first["user_email"] == "admin@example.com"
    assert set(first) >= {"skip_reason", "error", "rendered", "sent_at", "source"}


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("query", "count"),
    [
        ("?trigger=login", 3),
        ("?channel=email", 2),
        ("?status=failed", 1),
        ("?is_test=true", 1),
        ("?is_test=false", 3),
        ("?user=asha", 3),
        ("?trigger=login&channel=email&status=sent", 1),
    ],
)
def test_filters(admin_client, logs, query, count):
    assert admin_client.get(URL + query).json()["count"] == count


@pytest.mark.django_db
def test_since_filter(admin_client, logs):
    NotificationLog.objects.filter(pk=logs[0].pk).update(
        created_at=timezone.now() - timedelta(days=2)
    )
    since = (timezone.now() - timedelta(days=1)).isoformat()
    assert admin_client.get(URL, {"since": since}).json()["count"] == 3
    assert admin_client.get(URL, {"since": "yesterday"}).status_code == 400


@pytest.mark.django_db
def test_masking(admin_client, logs):
    results = {r["channel"]: r for r in admin_client.get(URL + "?trigger=login").json()["results"]}
    assert results["email"]["recipient"] == "a***@example.com"
    assert results["whatsapp"]["recipient"] == "+91******3210"
    assert results["webpush"]["skip_reason"] == "template_disabled"


@pytest.mark.django_db
def test_pagination(admin_client, seeded_triggers):
    NotificationLog.objects.bulk_create(
        [NotificationLog(trigger_key="login", channel="email", status="sent") for _ in range(30)]
    )
    page1 = admin_client.get(URL).json()
    assert len(page1["results"]) == 25 and page1["next"]
    assert len(admin_client.get(URL, {"page": 2}).json()["results"]) == 5


@pytest.mark.django_db
def test_log_survives_trigger_deletion(admin_client, seeded_triggers):
    from apps.notifications.models import Trigger

    custom = Trigger.objects.create(key="custom", name="Custom")
    NotificationLog.objects.create(trigger=custom, trigger_key="custom", channel="email")
    custom.delete()
    result = admin_client.get(URL).json()["results"][0]
    assert result["trigger_key"] == "custom" and result["trigger_name"] == "custom"


@pytest.mark.django_db
def test_summary_counts(admin_client, logs):
    data = admin_client.get(reverse("notifications-admin:logs-summary")).json()
    assert data["window_hours"] == 24
    assert data["by_channel"]["email"] == {"queued": 0, "sent": 2, "failed": 0, "skipped": 0}
    assert data["by_channel"]["whatsapp"]["failed"] == 1
    assert data["by_channel"]["webpush"]["skipped"] == 1


@pytest.mark.django_db
def test_admin_only(user_client, logs):
    assert user_client.get(URL).status_code == 403
    assert user_client.get(reverse("notifications-admin:logs-summary")).status_code == 403


@pytest.mark.django_db
def test_prune_logs(logs):
    NotificationLog.objects.filter(pk=logs[0].pk).update(
        created_at=timezone.now() - timedelta(days=40)
    )
    call_command("prune_logs", "--days", "30", verbosity=0)
    assert NotificationLog.objects.count() == 3
