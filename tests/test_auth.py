from datetime import timedelta
from unittest import mock

import pytest
from django.contrib.auth.tokens import default_token_generator
from django.urls import reverse
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

PASSWORD = "S3cure-pass!"


@pytest.fixture
def fire():
    with mock.patch("apps.accounts.views.fire_trigger") as patched:
        yield patched


def login(api_client, email="asha@example.com", password=PASSWORD):
    return api_client.post(reverse("auth:login"), {"email": email, "password": password})


@pytest.mark.django_db
def test_register_returns_user_and_tokens(api_client, fire):
    response = api_client.post(
        reverse("auth:register"),
        {
            "email": "New@Example.com",
            "password": "Another-s3cret",
            "first_name": "Ravi",
            "phone_number": "+919800000000",
        },
    )
    assert response.status_code == 201, response.json()
    body = response.json()
    assert body["user"]["email"] == "new@example.com"
    assert body["access"] and body["refresh"]
    fire.assert_not_called()


@pytest.mark.django_db
def test_register_rejects_bad_phone_and_duplicate(api_client, user):
    response = api_client.post(
        reverse("auth:register"),
        {"email": "ASHA@example.com", "password": "x", "first_name": "A", "phone_number": "123"},
    )
    assert response.status_code == 400
    errors = response.json()["errors"]
    assert "email" in errors and "phone_number" in errors


@pytest.mark.django_db
def test_login_returns_tokens_and_user(api_client, user, fire):
    response = login(api_client, email="ASHA@example.com")
    assert response.status_code == 200
    body = response.json()
    assert body["user"]["id"] == user.id
    assert body["access"] and body["refresh"]
    user.refresh_from_db()
    assert user.last_login and user.last_seen_at
    fire.assert_called_once()
    assert fire.call_args.args[0] == "login"
    assert "event_time" in fire.call_args.args[2]


@pytest.mark.django_db
def test_wrong_password_401(api_client, user, fire):
    response = login(api_client, password="nope")
    assert response.status_code == 401
    assert set(response.json()) == {"detail", "code", "errors"}
    fire.assert_not_called()


@pytest.mark.django_db
def test_login_succeeds_when_dispatch_errors(api_client, user, fire):
    fire.side_effect = RuntimeError("provider exploded")
    assert login(api_client).status_code == 200


@pytest.mark.django_db
def test_logout_blacklists_refresh(api_client, user, fire):
    tokens = login(api_client).json()
    api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access']}")
    fire.reset_mock()

    response = api_client.post(reverse("auth:logout"), {"refresh": tokens["refresh"]})
    assert response.status_code == 204
    fire.assert_called_once()
    assert fire.call_args.args[0] == "logout"

    refresh = api_client.post(reverse("auth:token-refresh"), {"refresh": tokens["refresh"]})
    assert refresh.status_code == 401


@pytest.mark.django_db
def test_logout_fires_once_even_if_repeated(api_client, user, fire):
    tokens = login(api_client).json()
    api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access']}")
    fire.reset_mock()
    for _ in range(3):
        assert (
            api_client.post(reverse("auth:logout"), {"refresh": tokens["refresh"]}).status_code
            == 204
        )
    assert fire.call_count == 1


@pytest.mark.django_db
def test_refresh_does_not_fire(api_client, user, fire):
    tokens = login(api_client).json()
    fire.reset_mock()
    response = api_client.post(reverse("auth:token-refresh"), {"refresh": tokens["refresh"]})
    assert response.status_code == 200
    fire.assert_not_called()


@pytest.mark.django_db
def test_me_get_and_patch(api_client, user):
    api_client.force_authenticate(user)
    me = api_client.get(reverse("auth:me")).json()
    assert me["email"] == user.email
    assert me["push_external_id"] == f"user_{user.pk}"  # what the browser passes to OneSignal

    response = api_client.patch(
        reverse("auth:me"), {"first_name": "Asha K", "email": "hacker@example.com"}
    )
    assert response.status_code == 200
    assert response.json()["first_name"] == "Asha K"
    assert response.json()["email"] == "asha@example.com"  # read-only
    ignored = api_client.patch(reverse("auth:me"), {"push_external_id": "user_999"})
    assert ignored.json()["push_external_id"] == f"user_{user.pk}"  # read-only

    bad = api_client.patch(reverse("auth:me"), {"phone_number": "98765"})
    assert bad.status_code == 400
    assert "phone_number" in bad.json()["errors"]


@pytest.mark.django_db
def test_last_seen_throttled(api_client, user):
    access = login(api_client).json()["access"]
    api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")

    stale = timezone.now() - timedelta(minutes=10)
    type(user).objects.filter(pk=user.pk).update(last_seen_at=stale)
    api_client.get(reverse("auth:me"))
    user.refresh_from_db()
    first = user.last_seen_at
    assert first > stale

    api_client.get(reverse("auth:me"))
    user.refresh_from_db()
    assert user.last_seen_at == first  # within 5 min -> no write


@pytest.mark.django_db
def test_password_reset_unknown_email_202(api_client, fire):
    response = api_client.post(reverse("auth:password-reset"), {"email": "ghost@example.com"})
    assert response.status_code == 202
    fire.assert_not_called()


@pytest.mark.django_db
def test_password_reset_context_has_link(api_client, user, fire, settings):
    settings.FRONTEND_URL = "https://front.example"
    response = api_client.post(reverse("auth:password-reset"), {"email": user.email})
    assert response.status_code == 202
    key, _user, ctx = fire.call_args.args
    assert key == "password_reset"
    assert ctx["reset_link"].startswith("https://front.example/reset-password?uid=")


@pytest.mark.django_db
def test_password_reset_confirm_flow(api_client, user):
    tokens = login(api_client).json()
    user.refresh_from_db()  # the token hash includes last_login, which login just set
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    url = reverse("auth:password-reset-confirm")

    weak = api_client.post(url, {"uid": uid, "token": token, "new_password": "123"})
    assert weak.status_code == 400 and "new_password" in weak.json()["errors"]

    ok = api_client.post(url, {"uid": uid, "token": token, "new_password": "Brand-new-pass-9"})
    assert ok.status_code == 204
    assert login(api_client, password="Brand-new-pass-9").status_code == 200

    # token is single use, and old refresh tokens are revoked
    again = api_client.post(url, {"uid": uid, "token": token, "new_password": "Other-pass-77"})
    assert again.status_code == 400
    refresh = api_client.post(reverse("auth:token-refresh"), {"refresh": tokens["refresh"]})
    assert refresh.status_code == 401


@pytest.mark.django_db
def test_push_subscription_saved(api_client, user):
    api_client.force_authenticate(user)
    response = api_client.post(reverse("push-subscription"), {"subscription_id": "sub-123"})
    assert response.status_code == 204
    user.refresh_from_db()
    assert user.push_subscription_id == "sub-123"


@pytest.mark.django_db
def test_auth_required(api_client):
    assert api_client.get(reverse("auth:me")).status_code == 401
    assert api_client.post(reverse("push-subscription"), {}).status_code == 401
