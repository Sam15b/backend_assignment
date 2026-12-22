import pytest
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
        email="admin@example.com", password="S3cure-pass!"
    )
