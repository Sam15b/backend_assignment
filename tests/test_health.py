import pytest
from django.urls import reverse


@pytest.mark.django_db
def test_health_ok_without_auth(api_client):
    response = api_client.get(reverse("health"))

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "db": "ok", "version": "dev"}


@pytest.mark.django_db
def test_health_reports_db_failure(api_client, monkeypatch):
    from apps.core import views

    def boom():
        raise RuntimeError("db down")

    monkeypatch.setattr(views.connection, "ensure_connection", boom)

    response = api_client.get(reverse("health"))

    assert response.status_code == 503
    assert response.json()["db"] == "error"
