from unittest import mock

import pytest
from django.core.management import call_command
from django.urls import reverse

from apps.notifications.models import Trigger

LIST_URL = reverse("notifications-admin:trigger-list")


def detail_url(trigger):
    return reverse("notifications-admin:trigger-detail", args=[trigger.pk])


@pytest.mark.django_db
def test_seed_idempotent(seeded_triggers):
    Trigger.objects.filter(key="login").update(name="Sign in", is_active=False)
    call_command("seed_notifications", verbosity=0)
    assert Trigger.objects.count() == 6
    login = Trigger.objects.get(key="login")
    assert login.is_system
    assert login.name == "Sign in" and not login.is_active  # admin edits survive redeploys
    assert list(Trigger.objects.values_list("key", flat=True)) == [
        "login",
        "logout",
        "inactive_1d",
        "inactive_1w",
        "password_reset",
        "order_placed",
    ]


@pytest.mark.django_db
def test_list_ordered(admin_client, seeded_triggers):
    response = admin_client.get(LIST_URL)
    assert response.status_code == 200
    assert [t["key"] for t in response.json()][:2] == ["login", "logout"]


@pytest.mark.django_db
def test_create_event_and_inactivity_triggers(admin_client, seeded_triggers):
    shipped = admin_client.post(
        LIST_URL,
        {"key": "order_shipped", "name": "Order shipped", "kind": "event", "is_system": True},
    )
    assert shipped.status_code == 201, shipped.json()
    assert shipped.json()["is_system"] is False
    assert shipped.json()["order"] == 7

    demo = admin_client.post(
        LIST_URL,
        {
            "key": "inactive_5m",
            "name": "Not logged in 5 min (demo)",
            "kind": "inactivity",
            "inactivity_minutes": 5,
        },
    )
    assert demo.status_code == 201, demo.json()
    assert demo.json()["inactivity_minutes"] == 5


@pytest.mark.django_db
def test_inactivity_requires_minutes(admin_client, seeded_triggers):
    response = admin_client.post(LIST_URL, {"key": "idle", "name": "Idle", "kind": "inactivity"})
    assert response.status_code == 400
    assert "inactivity_minutes" in response.json()["errors"]


@pytest.mark.django_db
@pytest.mark.parametrize("key", ["Login", "1abc", "a", "has-dash", "login"])
def test_key_validation(admin_client, seeded_triggers, key):
    response = admin_client.post(LIST_URL, {"key": key, "name": "X", "kind": "event"})
    assert response.status_code == 400
    assert "key" in response.json()["errors"]


@pytest.mark.django_db
def test_system_trigger_not_deletable(admin_client, seeded_triggers):
    response = admin_client.delete(detail_url(seeded_triggers["login"]))
    assert response.status_code == 409
    assert response.json()["code"] == "system_trigger"


@pytest.mark.django_db
def test_custom_trigger_deletable(admin_client, seeded_triggers):
    custom = Trigger.objects.create(key="custom", name="Custom")
    assert admin_client.delete(detail_url(custom)).status_code == 204
    assert not Trigger.objects.filter(pk=custom.pk).exists()


@pytest.mark.django_db
def test_key_immutable_for_system(admin_client, seeded_triggers):
    url = detail_url(seeded_triggers["login"])
    assert admin_client.patch(url, {"key": "signin"}).status_code == 400
    assert admin_client.patch(url, {"kind": "inactivity"}).status_code == 400
    ok = admin_client.patch(url, {"name": "Sign in", "is_active": False})
    assert ok.status_code == 200
    assert ok.json()["name"] == "Sign in" and ok.json()["is_active"] is False


@pytest.mark.django_db
def test_manual_fire_calls_dispatcher(admin_client, admin_user, user, seeded_triggers):
    with mock.patch("apps.notifications.dispatcher.fire_trigger", return_value=[1, 2]) as fire:
        url = reverse("notifications-admin:trigger-fire", args=[seeded_triggers["inactive_1w"].pk])
        response = admin_client.post(url, {"user_id": user.pk})
    assert response.status_code == 200
    assert response.json()["log_ids"] == [1, 2]
    fire.assert_called_once_with("inactive_1w", user, {"days_inactive": "7"}, source="manual")

    with mock.patch("apps.notifications.dispatcher.fire_trigger", return_value=[]) as fire:
        url = reverse("notifications-admin:trigger-fire", args=[seeded_triggers["login"].pk])
        admin_client.post(url, {})
    assert fire.call_args.args[1] == admin_user  # defaults to the current admin


@pytest.mark.django_db
def test_non_admin_forbidden(user_client, seeded_triggers):
    login = seeded_triggers["login"]
    assert user_client.get(LIST_URL).status_code == 403
    assert user_client.post(LIST_URL, {}).status_code == 403
    assert user_client.patch(detail_url(login), {}).status_code == 403
    assert user_client.delete(detail_url(login)).status_code == 403
    fire_url = reverse("notifications-admin:trigger-fire", args=[login.pk])
    assert user_client.post(fire_url, {}).status_code == 403
