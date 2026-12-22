from unittest import mock

import pytest
from django.db import transaction
from django.utils import timezone

from apps.notifications.dispatcher import deliver, fire_trigger, mark_stale_queued_logs_failed
from apps.notifications.models import NotificationLog, Template, WaStatus


@pytest.mark.django_db
def test_fires_all_enabled_channels(
    full_matrix, user, mock_providers, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        log_ids = fire_trigger("login", user, {"event_time": "now"})
    logs = NotificationLog.objects.filter(pk__in=log_ids)
    assert {log.channel: log.status for log in logs} == {
        "whatsapp": "sent",
        "email": "sent",
        "webpush": "sent",
    }
    assert {log.provider_message_id for log in logs} == {"wamid.1", "pm-1", "notif-1"}
    assert all(log.sent_at and log.source == "event" for log in logs)
    assert logs.get(channel="whatsapp").recipient == "919876543210"
    assert logs.get(channel="webpush").recipient == f"user_{user.pk}"


@pytest.mark.django_db
def test_queued_until_commit(full_matrix, user, mock_providers, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        log_ids = fire_trigger("login", user)
    assert len(callbacks) == 3
    assert set(NotificationLog.objects.filter(pk__in=log_ids).values_list("status", flat=True)) == {
        "queued"
    }


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("setup", "channel", "reason"),
    [
        (lambda t: t.filter(channel="email").delete(), "email", "no_template"),
        (
            lambda t: t.filter(channel="email").update(is_enabled=False),
            "email",
            "template_disabled",
        ),
        (
            lambda t: t.filter(channel="whatsapp").update(wa_status=WaStatus.PENDING),
            "whatsapp",
            "not_approved",
        ),
        (lambda t: t.filter(channel="webpush").update(title=""), "webpush", "incomplete"),
    ],
)
def test_skip_reasons_matrix(
    full_matrix,
    user,
    mock_providers,
    django_capture_on_commit_callbacks,
    template_mode,
    setup,
    channel,
    reason,
):
    setup(Template.objects.filter(trigger__key="login"))
    with django_capture_on_commit_callbacks(execute=True):
        log_ids = fire_trigger("login", user)
    logs = {log.channel: log for log in NotificationLog.objects.filter(pk__in=log_ids)}
    assert logs[channel].status == "skipped"
    assert logs[channel].skip_reason == reason
    others = [c for c in ("whatsapp", "email", "webpush") if c != channel]
    assert all(logs[c].status == "sent" for c in others)


@pytest.mark.django_db
def test_missing_recipient(full_matrix, user, mock_providers, django_capture_on_commit_callbacks):
    user.phone_number = ""
    user.save()
    with django_capture_on_commit_callbacks(execute=True):
        log_ids = fire_trigger("login", user)
    wa = NotificationLog.objects.get(pk__in=log_ids, channel="whatsapp")
    assert wa.skip_reason == "missing_recipient"


@pytest.mark.django_db
def test_trigger_inactive_single_skip(full_matrix, user):
    full_matrix["login"].is_active = False
    full_matrix["login"].save()
    log_ids = fire_trigger("login", user)
    assert len(log_ids) == 1
    assert NotificationLog.objects.get(pk=log_ids[0]).skip_reason == "trigger_inactive"


@pytest.mark.django_db
def test_empty_cells_can_be_left_out_of_logs(seeded_triggers, user, settings):
    settings.NOTIFICATION_LOG_EMPTY_CELLS = False
    assert fire_trigger("logout", user) == []


@pytest.mark.django_db
def test_failure_isolated_per_channel(
    full_matrix, user, mock_providers, django_capture_on_commit_callbacks
):
    from apps.notifications.channels.email import POSTMARK_URL

    mock_providers.replace(
        "POST", POSTMARK_URL, json={"ErrorCode": 406, "Message": "Inactive recipient"}, status=422
    )
    with (
        mock.patch(
            "apps.notifications.channels.webpush.WebPushChannel.send",
            side_effect=RuntimeError("boom"),
        ),
        django_capture_on_commit_callbacks(execute=True),
    ):
        log_ids = fire_trigger("login", user)
    logs = {log.channel: log for log in NotificationLog.objects.filter(pk__in=log_ids)}
    assert logs["whatsapp"].status == "sent"
    assert logs["email"].status == "failed"
    assert logs["email"].error == "Postmark 406: Inactive recipient"
    assert logs["webpush"].status == "failed" and "Internal error" in logs["webpush"].error


@pytest.mark.django_db
def test_rendered_snapshot_stored(full_matrix, user, mock_providers):
    log_ids = fire_trigger("login", user, {"event_time": "22 Dec 2026, 10:30"})
    email = NotificationLog.objects.get(pk__in=log_ids, channel="email")
    assert email.rendered["subject"] == "You logged in successfully"
    assert "Hi Asha" in email.rendered["body"] and "22 Dec 2026, 10:30" in email.rendered["body"]
    Template.objects.filter(pk=email.template_id).update(subject="Changed later")
    email.refresh_from_db()
    assert email.rendered["subject"] == "You logged in successfully"
    wa = NotificationLog.objects.get(pk__in=log_ids, channel="whatsapp")
    assert "Asha" in wa.rendered["body"]  # plain text with variables filled in (CR-01)
    assert "wa_parameters" not in wa.rendered


@pytest.mark.django_db(transaction=True)
def test_not_sent_if_transaction_rolls_back(full_matrix, user):
    with mock.patch("apps.notifications.dispatcher.deliver") as deliver_mock:
        with pytest.raises(RuntimeError), transaction.atomic():
            fire_trigger("login", user)
            raise RuntimeError("login failed after firing")
    deliver_mock.assert_not_called()
    assert not NotificationLog.objects.exists()


@pytest.mark.django_db
def test_unknown_trigger_noop(user, caplog):
    assert fire_trigger("nope", user) == []
    assert "trigger.unknown" in caplog.text


@pytest.mark.django_db
def test_fire_never_raises(user, seeded_triggers):
    with mock.patch("apps.notifications.dispatcher.build_context", side_effect=ValueError):
        assert fire_trigger("login", user) == []


@pytest.mark.django_db
def test_deliver_ignores_non_queued(full_matrix, user):
    log = NotificationLog.objects.create(trigger_key="login", channel="email", status="sent")
    assert deliver(log.pk) is None


@pytest.mark.django_db
def test_stale_queued_logs_marked_failed(db):
    old = NotificationLog.objects.create(trigger_key="login", channel="email", status="queued")
    NotificationLog.objects.filter(pk=old.pk).update(
        created_at=timezone.now() - timezone.timedelta(minutes=11)
    )
    fresh = NotificationLog.objects.create(trigger_key="login", channel="email", status="queued")
    assert mark_stale_queued_logs_failed() == 1
    old.refresh_from_db()
    fresh.refresh_from_db()
    assert old.status == "failed" and old.error.startswith("worker_lost")
    assert fresh.status == "queued"


@pytest.mark.django_db
def test_manual_fire_returns_results(
    admin_client, full_matrix, user, mock_providers, django_capture_on_commit_callbacks
):
    from django.urls import reverse

    Template.objects.filter(trigger__key="logout", channel="email").update(is_enabled=False)
    url = reverse("notifications-admin:trigger-fire", args=[full_matrix["logout"].pk])
    response = admin_client.post(url, {"user_id": user.pk})
    results = {r["channel"]: r for r in response.json()["results"]}
    assert results["email"]["status"] == "skipped"
    assert results["email"]["skip_reason"] == "template_disabled"
    assert results["whatsapp"]["status"] == "queued"
    assert NotificationLog.objects.filter(source="manual").count() == 3
