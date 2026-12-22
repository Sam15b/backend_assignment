import pytest
from django.core.management import call_command
from rest_framework.test import APIClient


@pytest.fixture
def api_client():
    return APIClient()


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user(
        email="asha@example.com",
        password="S3cure-pass!",
        first_name="Asha",
        phone_number="+919876543210",
    )


@pytest.fixture
def admin_user(django_user_model):
    return django_user_model.objects.create_superuser(
        email="admin@example.com",
        password="S3cure-pass!",
        first_name="Admin",
        phone_number="+919811111111",
    )


@pytest.fixture
def admin_client(admin_user):
    client = APIClient()
    client.force_authenticate(admin_user)
    return client


@pytest.fixture
def user_client(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


@pytest.fixture
def seeded_triggers(db):
    from apps.notifications.models import Trigger

    call_command("seed_notifications", verbosity=0)
    return {t.key: t for t in Trigger.objects.all()}
