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


@pytest.fixture
def full_matrix(seeded_triggers):
    """Every login/logout cell filled and enabled; WhatsApp approved."""
    from apps.notifications.models import Template, WaStatus

    call_command("seed_notifications", "--with-templates", verbosity=0)
    Template.objects.update(is_enabled=True)
    Template.objects.filter(channel="whatsapp").update(
        wa_status=WaStatus.APPROVED, wa_template_id="tpl"
    )
    return seeded_triggers


@pytest.fixture
def mock_providers(settings):
    """Configure all three providers and mock their APIs. No real HTTP leaves the test."""
    import responses

    from apps.notifications.channels.email import POSTMARK_URL
    from apps.notifications.channels.webpush import ONESIGNAL_URL

    settings.EMAIL_PROVIDER = "postmark"
    settings.POSTMARKAPP_TOKEN = "pm-token"
    settings.POSTMARK_FROM_EMAIL = "sender@example.com"
    settings.WHATSAPP_ACCESS_TOKEN = "meta-token"
    settings.WHATSAPP_PHONE_NUMBER_ID = "phone-1"
    settings.WHATSAPP_BUSINESS_ACCOUNT_ID = "waba-1"
    settings.WHATSAPP_API_VERSION = "v23.0"
    settings.ONESIGNAL_APP_ID = "app-1"
    settings.ONESIGNAL_REST_API_KEY = "os-key"

    with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
        rsps.post(POSTMARK_URL, json={"ErrorCode": 0, "MessageID": "pm-1"})
        rsps.post(
            "https://graph.facebook.com/v23.0/phone-1/messages",
            json={"messages": [{"id": "wamid.1"}]},
        )
        rsps.post(ONESIGNAL_URL, json={"id": "notif-1"})
        yield rsps


@pytest.fixture(autouse=True)
def clear_throttle_cache():
    """Throttle counters live in the cache; never let them leak between tests."""
    from django.core.cache import cache

    cache.clear()
    yield
    cache.clear()


@pytest.fixture(autouse=True)
def block_real_http(monkeypatch):
    """
    No test may reach a real provider. ``responses`` patches the same method on top
    of this guard while it is active, so mocked calls still work.
    """
    from requests.adapters import HTTPAdapter

    def blocked(self, request, *args, **kwargs):
        raise RuntimeError(f"Real HTTP call attempted in tests: {request.method} {request.url}")

    monkeypatch.setattr(HTTPAdapter, "send", blocked)


@pytest.fixture
def template_mode(settings):
    """WhatsApp via Meta templates + approval (BE-08) instead of plain text (CR-01)."""
    settings.WHATSAPP_SEND_MODE = "template"
