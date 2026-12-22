import pytest
from django.core.exceptions import ValidationError


@pytest.mark.django_db
def test_create_user_uses_email_and_lowercases(django_user_model):
    user = django_user_model.objects.create_user(email="Asha@Example.COM", password="x-pass-123")

    assert user.email == "asha@example.com"
    assert user.check_password("x-pass-123")
    assert not user.is_staff
    assert not hasattr(user, "username") or user.username is None


@pytest.mark.django_db
def test_create_superuser_flags(admin_user):
    assert admin_user.is_staff and admin_user.is_superuser


@pytest.mark.django_db
def test_email_required(django_user_model):
    with pytest.raises(ValueError):
        django_user_model.objects.create_user(email="", password="x")


@pytest.mark.django_db
def test_channel_helpers(user):
    assert user.whatsapp_number == "919876543210"
    assert user.push_external_id == f"user_{user.pk}"


@pytest.mark.django_db
def test_push_external_id_avoids_onesignal_blocked_ids(django_user_model):
    """OneSignal rejects bare ids like "1"; ours are always namespaced."""
    first = django_user_model(pk=1, email="first@example.com")
    assert first.push_external_id == "user_1"


@pytest.mark.django_db
@pytest.mark.parametrize("phone", ["9876543210", "+0123456789", "+91 98765 43210", "+1234"])
def test_invalid_phone_rejected(user, phone):
    user.phone_number = phone
    with pytest.raises(ValidationError):
        user.full_clean()
