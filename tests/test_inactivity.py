from datetime import timedelta

import pytest
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone
from freezegun import freeze_time

from apps.notifications.inactivity import run_inactivity_check
from apps.notifications.models import InactivityNotice, NotificationLog, Trigger


def away(user, **delta):
    user.last_seen_at = timezone.now() - timedelta(**delta)
    user.save(update_fields=["last_seen_at"])


def fired_keys():
    return sorted(set(NotificationLog.objects.values_list("trigger_key", flat=True)))


@pytest.mark.django_db
def test_fires_after_threshold_only(full_matrix, user):
    away(user, hours=23)
    assert run_inactivity_check()["fired"] == 0
    away(user, hours=25)
    assert run_inactivity_check() == {"checked": 1, "fired": 1}
    assert fired_keys() == ["inactive_1d"]
    log = NotificationLog.objects.filter(trigger_key="inactive_1d", channel="email").get()
    assert log.source == "cron"


@pytest.mark.django_db
def test_once_per_absence(full_matrix, user):
    away(user, hours=25)
    run_inactivity_check()
    assert run_inactivity_check() == {"checked": 0, "fired": 0}
    assert InactivityNotice.objects.count() == 1


@pytest.mark.django_db
def test_long_absence_fires_both(full_matrix, user):
    away(user, days=8)
    assert run_inactivity_check()["fired"] == 2
    assert fired_keys() == ["inactive_1d", "inactive_1w"]
    push = NotificationLog.objects.get(trigger_key="inactive_1w", channel="webpush")
    assert push.rendered["body"] == "It's been 8 days, Asha!"


@pytest.mark.django_db
def test_new_absence_fires_again(full_matrix, user):
    away(user, hours=25)
    run_inactivity_check()
    with freeze_time(timezone.now() + timedelta(days=2)):
        user.last_seen_at = timezone.now() - timedelta(hours=26)  # came back, left again
        user.save(update_fields=["last_seen_at"])
        assert run_inactivity_check()["fired"] == 1
    assert InactivityNotice.objects.count() == 2


@pytest.mark.django_db
def test_never_seen_ignored(full_matrix, user):
    assert user.last_seen_at is None
    assert run_inactivity_check() == {"checked": 0, "fired": 0}


@pytest.mark.django_db
def test_inactive_trigger_row_ignored(full_matrix, user):
    Trigger.objects.filter(key="inactive_1d").update(is_active=False)
    away(user, hours=25)
    assert run_inactivity_check()["fired"] == 0


@pytest.mark.django_db
def test_custom_demo_trigger(seeded_triggers, user):
    Trigger.objects.create(
        key="idle_5m", name="Idle 5 min", kind="inactivity", inactivity_minutes=5
    )
    away(user, minutes=6)
    assert run_inactivity_check()["fired"] == 1


@pytest.mark.django_db
def test_inactive_users_skipped(full_matrix, user):
    away(user, days=2)
    user.is_active = False
    user.save()
    assert run_inactivity_check()["checked"] == 0


@pytest.mark.django_db
def test_cron_secret_required(api_client, seeded_triggers):
    url = reverse("cron:inactivity")
    assert api_client.post(url).status_code == 403
    assert api_client.post(url, HTTP_X_CRON_SECRET="wrong").status_code == 403
    response = api_client.post(url, HTTP_X_CRON_SECRET="test-cron-secret")
    assert response.status_code == 200
    assert response.json() == {"checked": 0, "fired": 0}


@pytest.mark.django_db
def test_cron_disabled_without_secret(api_client, settings):
    settings.CRON_SECRET = ""
    assert api_client.post(reverse("cron:inactivity"), HTTP_X_CRON_SECRET="").status_code == 403


@pytest.mark.django_db
def test_stale_queued_logs_marked_failed_by_cron(seeded_triggers):
    log = NotificationLog.objects.create(trigger_key="login", channel="email", status="queued")
    NotificationLog.objects.filter(pk=log.pk).update(
        created_at=timezone.now() - timedelta(minutes=30)
    )
    run_inactivity_check()
    log.refresh_from_db()
    assert log.status == "failed"


@pytest.mark.django_db
def test_management_command(full_matrix, user, capsys):
    away(user, hours=25)
    call_command("check_inactivity")
    assert "fired 1" in capsys.readouterr().out
