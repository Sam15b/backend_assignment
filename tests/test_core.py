import pytest
from rest_framework import exceptions
from rest_framework.test import APIRequestFactory

from apps.core.exceptions import Conflict, api_exception_handler
from apps.core.permissions import HasCronSecret, IsAdmin


def test_validation_error_shape():
    response = api_exception_handler(
        exceptions.ValidationError({"email": ["Required."]}), context={}
    )
    assert response.status_code == 400
    assert response.data == {
        "detail": "Validation failed.",
        "code": "invalid",
        "errors": {"email": ["Required."]},
    }


def test_api_exception_shape():
    response = api_exception_handler(exceptions.NotAuthenticated(), context={})
    assert response.status_code == 401
    assert response.data["code"] == "not_authenticated"
    assert response.data["errors"] == {}


def test_conflict_exception():
    response = api_exception_handler(Conflict("Cell already has a template."), context={})
    assert response.status_code == 409
    assert response.data["detail"] == "Cell already has a template."
    assert response.data["code"] == "conflict"


@pytest.mark.parametrize(
    ("header", "allowed"),
    [("test-cron-secret", True), ("wrong", False), (None, False)],
)
def test_cron_secret_permission(header, allowed):
    headers = {"HTTP_X_CRON_SECRET": header} if header else {}
    request = APIRequestFactory().post("/api/cron/inactivity/", **headers)
    assert HasCronSecret().has_permission(request, view=None) is allowed


@pytest.mark.django_db
def test_is_admin_permission(user, admin_user):
    request = APIRequestFactory().get("/")
    request.user = user
    assert IsAdmin().has_permission(request, view=None) is False
    request.user = admin_user
    assert IsAdmin().has_permission(request, view=None) is True
