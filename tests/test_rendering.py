import pytest
from django.urls import reverse
from rest_framework.exceptions import ValidationError

from apps.notifications.models import Template, Trigger
from apps.notifications.rendering import (
    build_context,
    extract_variables,
    render,
    render_template,
    sample_context,
    validate_variables,
    whatsapp_mapping,
    whatsapp_parameters,
)


@pytest.fixture
def login_trigger():
    return Trigger(key="login", name="Login", kind="event")


@pytest.fixture
def idle_trigger():
    return Trigger(key="inactive_1w", name="Idle", kind="inactivity", inactivity_minutes=10080)


def test_extract_order_and_dedupe():
    assert extract_variables("{{b}} {{ a }} {{b}}", "{{c}} {{a}}") == ["b", "a", "c"]
    assert extract_variables(None, "") == []


def test_unknown_variable_rejected(login_trigger):
    with pytest.raises(ValidationError) as exc:
        validate_variables(login_trigger, {"body": "Hi {{frist_name}}"})
    message = exc.value.detail["body"][0]
    assert "Unknown variable {{frist_name}}" in message
    assert "Did you mean {{first_name}}" in message


@pytest.mark.parametrize("text", ["Hi {{ first_name }", "Hi {first_name}}", "Hi {first_name}"])
def test_malformed_braces_rejected(login_trigger, text):
    with pytest.raises(ValidationError) as exc:
        validate_variables(login_trigger, {"body": text})
    assert "Malformed placeholder" in exc.value.detail["body"][0]


def test_trigger_specific_vars(login_trigger, idle_trigger):
    reset = Trigger(key="password_reset", name="Reset", kind="event")
    validate_variables(reset, {"body": "{{reset_link}}"})
    with pytest.raises(ValidationError):
        validate_variables(login_trigger, {"body": "{{reset_link}}"})
    validate_variables(idle_trigger, {"body": "{{days_inactive}} days"})
    custom_idle = Trigger(key="idle_5m", name="Idle 5m", kind="inactivity", inactivity_minutes=5)
    validate_variables(custom_idle, {"body": "{{days_inactive}}"})


@pytest.mark.django_db
def test_fallback_used(login_trigger, django_user_model):
    nameless = django_user_model(email="x@example.com", first_name="")
    ctx = build_context(login_trigger, nameless, {})
    assert render("Hi {{first_name}}", ctx) == "Hi there"
    assert ctx["event_time"]  # default event time


def test_html_escaping(login_trigger, settings, template_mode):
    ctx = {"first_name": "<script>alert(1)</script>", "site_name": "S"}
    email = Template(
        trigger=login_trigger,
        channel="email",
        subject="Hi {{first_name}}",
        body="Hi {{first_name}}",
    )
    rendered = render_template(email, ctx)
    assert "<script>" not in rendered.body_html
    assert "&lt;script&gt;" in rendered.body_html
    assert rendered.body == "Hi <script>alert(1)</script>"

    wa = Template(trigger=login_trigger, channel="whatsapp", body="Hi {{first_name}}!")
    assert render_template(wa, ctx).wa_parameters == ["<script>alert(1)</script>"]

    custom_html = Template(
        trigger=login_trigger,
        channel="email",
        subject="s",
        body="b",
        body_html="<p>Hi <b>{{first_name}}</b></p>",
    )
    html = render_template(custom_html, ctx).body_html
    assert html.startswith("<p>Hi <b>&lt;script&gt;")


def test_generated_html_links_and_paragraphs(login_trigger):
    tpl = Template(
        trigger=login_trigger, channel="email", subject="s", body="Line 1\n\nGo https://x.io"
    )
    html = render_template(tpl, {}).body_html
    assert html.count("<p>") == 2
    assert '<a href="https://x.io"' in html


def test_whatsapp_positional_mapping():
    mapping, meta_body = whatsapp_mapping("{{site_name}} hi {{first_name}} {{site_name}}")
    assert mapping == {"1": "site_name", "2": "first_name"}
    assert meta_body == "{{1}} hi {{2}} {{1}}"
    params = whatsapp_parameters(mapping, {"site_name": "S", "first_name": ""})
    assert params == ["S", "-"]  # never empty for Meta


def test_webpush_relative_url(login_trigger, settings):
    settings.FRONTEND_URL = "https://front.example"
    tpl = Template(trigger=login_trigger, channel="webpush", title="T", body="B", url="/shop")
    assert render_template(tpl, {}).url == "https://front.example/shop"
    tpl.url = None
    assert render_template(tpl, {}).url == "https://front.example"


def test_sample_context_precedence(login_trigger):
    tpl = Template(trigger=login_trigger, channel="email", sample_values={"first_name": "Ravi"})
    ctx = sample_context(login_trigger, tpl, {"site_name": "Override", "first_name": ""})
    assert ctx["site_name"] == "Override"
    assert ctx["first_name"] == "there"  # blank override -> fallback
    assert sample_context(login_trigger, tpl)["first_name"] == "Ravi"


def test_sample_context_uses_settings_and_sender(login_trigger, settings, django_user_model):
    settings.SITE_NAME = "StarClinch Assignment"
    settings.FRONTEND_URL = "https://front.example"
    ctx = sample_context(login_trigger)
    assert ctx["site_name"] == "StarClinch Assignment"
    assert ctx["site_url"] == "https://front.example"

    admin = django_user_model(first_name="Syed", email="admin@example.com")
    ctx = sample_context(login_trigger, user=admin)
    assert ctx["first_name"] == "Syed" and ctx["email"] == "admin@example.com"
    assert ctx["event_time"] != "22 Dec 2026, 10:30"  # the current time

    # Explicit per-template samples still win over the sender's values; blanks don't.
    tpl = Template(
        trigger=login_trigger, channel="email", sample_values={"first_name": "Ravi", "email": ""}
    )
    ctx = sample_context(login_trigger, tpl, user=admin)
    assert ctx["first_name"] == "Ravi" and ctx["email"] == "admin@example.com"


# ----------------------------------------------------------------------------- API


@pytest.mark.django_db
def test_variables_endpoint(admin_client, seeded_triggers):
    response = admin_client.get(reverse("notifications-admin:variables"))
    assert response.status_code == 200
    data = response.json()
    assert {"key": "first_name", "label": "User first name", "sample": "Asha"} in data["common"]
    assert data["by_trigger"]["login"] == []
    assert [v["key"] for v in data["by_trigger"]["password_reset"]] == ["reset_link"]
    assert [v["key"] for v in data["by_trigger"]["inactive_1d"]] == ["days_inactive"]


@pytest.mark.django_db
def test_save_with_typo_returns_400(admin_client, seeded_triggers):
    response = admin_client.post(
        reverse("notifications-admin:template-list"),
        {
            "trigger": seeded_triggers["logout"].pk,
            "channel": "email",
            "subject": "Bye",
            "body": "Hi {{frist_name}}",
        },
        format="json",
    )
    assert response.status_code == 400
    assert "Did you mean {{first_name}}" in response.json()["errors"]["body"][0]


@pytest.mark.django_db
def test_preview_endpoint(admin_client, seeded_triggers, template_mode):
    tpl = Template.objects.create(
        trigger=seeded_triggers["logout"],
        channel="whatsapp",
        body="Bye {{first_name}}, see you at {{site_name}}!",
        sample_values={"first_name": "Ravi"},
        wa_name="logout_whatsapp_v1",
    )
    url = reverse("notifications-admin:template-preview", args=[tpl.pk])

    data = admin_client.post(url, {}, format="json").json()
    assert data["rendered"]["body"] == "Bye Ravi, see you at StarClinch Demo!"
    assert data["variable_mapping"] == {"1": "first_name", "2": "site_name"}
    assert data["meta_body"] == "Bye {{1}}, see you at {{2}}!"
    assert data["missing"] == []

    nameless = admin_client.post(url, {"context": {"first_name": ""}}, format="json").json()
    assert nameless["rendered"]["body"].startswith("Bye there,")
