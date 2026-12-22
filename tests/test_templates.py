import pytest
from django.core.management import call_command
from django.urls import reverse

from apps.notifications.models import Template, Trigger, WaStatus

CREATE_URL = reverse("notifications-admin:template-list")
MATRIX_URL = reverse("notifications-admin:matrix")


def detail_url(tpl):
    return reverse("notifications-admin:template-detail", args=[tpl.pk])


def toggle_url(tpl):
    return reverse("notifications-admin:template-toggle", args=[tpl.pk])


VALID = {
    "email": {"subject": "You logged in", "body": "Hi {{first_name}}"},
    "whatsapp": {"body": "Hi {{first_name}}, welcome back to {{site_name}}!"},
    "webpush": {"title": "Welcome back!", "body": "Hi {{first_name}}", "url": "/dashboard"},
}


@pytest.fixture
def empty_triggers(db):
    """Seeded triggers with no templates in any cell."""
    call_command("seed_notifications", verbosity=0)
    Template.objects.all().delete()
    return {t.key: t for t in Trigger.objects.all()}


def create(client, trigger, channel, **overrides):
    payload = {"trigger": trigger.pk, "channel": channel, **VALID[channel], **overrides}
    return client.post(CREATE_URL, payload, format="json")


@pytest.mark.django_db
@pytest.mark.parametrize("channel", ["email", "whatsapp", "webpush"])
def test_create_each_channel_valid(admin_client, admin_user, empty_triggers, channel):
    response = create(admin_client, empty_triggers["login"], channel)
    assert response.status_code == 201, response.json()
    body = response.json()
    assert body["is_enabled"] is False  # new templates start off
    assert "first_name" in body["variables"]
    tpl = Template.objects.get(pk=body["id"])
    assert tpl.updated_by == admin_user
    if channel == "whatsapp":
        assert body["wa_status"] == "DRAFT"
        assert body["wa_name"] == "login_whatsapp_v1"
        assert body["is_ready"] is True  # plain-text mode: no approval needed (CR-01)
    else:
        assert body["wa_status"] is None
        assert body["is_ready"] is True


@pytest.mark.django_db
def test_cell_unique(admin_client, empty_triggers):
    assert create(admin_client, empty_triggers["login"], "email").status_code == 201
    again = create(admin_client, empty_triggers["login"], "email")
    assert again.status_code == 409
    assert again.json()["code"] == "cell_taken"


@pytest.mark.django_db
def test_channel_specific_validation(admin_client, empty_triggers):
    login = empty_triggers["login"]
    no_subject = create(admin_client, login, "email", subject="")
    assert no_subject.status_code == 400
    assert "subject" in no_subject.json()["errors"]

    long_title = create(admin_client, login, "webpush", title="x" * 65)
    assert long_title.status_code == 400
    assert "title" in long_title.json()["errors"]

    long_push = create(admin_client, login, "webpush", body="x" * 241)
    assert "body" in long_push.json()["errors"]

    long_wa = create(admin_client, login, "whatsapp", body="Hi " + "x" * 1030)
    assert "body" in long_wa.json()["errors"]

    bad_url = create(admin_client, login, "webpush", url="javascript:alert(1)")
    assert "url" in bad_url.json()["errors"]


@pytest.mark.django_db
def test_fields_of_other_channels_dropped(admin_client, empty_triggers):
    response = create(admin_client, empty_triggers["login"], "webpush", subject="ignored")
    assert response.status_code == 201
    assert response.json()["subject"] is None


@pytest.mark.django_db
def test_cannot_move_cell(admin_client, empty_triggers):
    tpl = Template.objects.get(
        pk=create(admin_client, empty_triggers["login"], "email").json()["id"]
    )
    response = admin_client.patch(detail_url(tpl), {"channel": "webpush"}, format="json")
    assert response.status_code == 400
    response = admin_client.patch(
        detail_url(tpl), {"trigger": empty_triggers["logout"].pk}, format="json"
    )
    assert response.status_code == 400


@pytest.mark.django_db
def test_toggle_only_changes_flag(admin_client, empty_triggers):
    tpl = Template.objects.get(
        pk=create(admin_client, empty_triggers["login"], "email").json()["id"]
    )
    before = Template.objects.get(pk=tpl.pk)

    response = admin_client.post(toggle_url(tpl), {"is_enabled": True}, format="json")
    assert response.status_code == 200
    assert response.json()["is_enabled"] is True

    after = Template.objects.get(pk=tpl.pk)
    assert after.is_enabled
    assert after.updated_at > before.updated_at
    assert (after.subject, after.body) == (before.subject, before.body)

    assert admin_client.post(toggle_url(tpl), {}, format="json").status_code == 400


@pytest.mark.django_db
def test_is_enabled_not_writable_via_patch(admin_client, empty_triggers):
    tpl_id = create(admin_client, empty_triggers["login"], "email").json()["id"]
    admin_client.patch(f"{CREATE_URL}{tpl_id}/", {"is_enabled": True}, format="json")
    assert Template.objects.get(pk=tpl_id).is_enabled is False


@pytest.mark.django_db
@pytest.mark.usefixtures("template_mode")
def test_whatsapp_edit_resets_status(admin_client, empty_triggers):
    tpl = Template.objects.get(
        pk=create(admin_client, empty_triggers["login"], "whatsapp").json()["id"]
    )
    Template.objects.filter(pk=tpl.pk).update(wa_status=WaStatus.APPROVED, wa_template_id="123")

    # non-content change keeps approval
    same = admin_client.patch(
        detail_url(tpl), {"sample_values": {"first_name": "A"}}, format="json"
    )
    assert same.json()["wa_status"] == "APPROVED"

    response = admin_client.patch(
        detail_url(tpl), {"body": "Hello {{first_name}}, nice to see you!"}, format="json"
    )
    assert response.status_code == 200
    body = response.json()
    assert body["wa_status"] == "DRAFT"
    assert body["is_ready"] is False
    assert body["wa_version"] == 2
    assert body["wa_name"] == "login_whatsapp_v2"
    assert Template.objects.get(pk=tpl.pk).wa_template_id == ""


@pytest.mark.django_db
def test_delete_clears_cell(admin_client, empty_triggers):
    tpl_id = create(admin_client, empty_triggers["login"], "email").json()["id"]
    assert admin_client.delete(f"{CREATE_URL}{tpl_id}/").status_code == 204
    assert create(admin_client, empty_triggers["login"], "email").status_code == 201


@pytest.mark.django_db
def test_matrix_shape(admin_client, empty_triggers):
    create(admin_client, empty_triggers["login"], "email")
    response = admin_client.get(MATRIX_URL)
    assert response.status_code == 200
    data = response.json()
    assert data["channels"] == ["whatsapp", "email", "webpush"]
    assert len(data["rows"]) == 6
    login = data["rows"][0]
    assert login["trigger"]["key"] == "login"
    assert login["cells"]["email"]["subject"] == "You logged in"
    assert login["cells"]["whatsapp"] is None and login["cells"]["webpush"] is None


@pytest.mark.django_db
def test_matrix_query_count(admin_client, django_assert_max_num_queries):
    call_command("seed_notifications", "--with-templates", verbosity=0)
    assert Template.objects.count() == 16
    with django_assert_max_num_queries(4):
        response = admin_client.get(MATRIX_URL)
    assert response.status_code == 200


@pytest.mark.django_db
def test_seed_creates_starter_templates_once(db):
    call_command("seed_notifications", verbosity=0)
    cells = set(Template.objects.values_list("trigger__key", "channel"))
    assert cells == {("login", "email"), ("login", "webpush"), ("password_reset", "email")}
    assert all(Template.objects.values_list("is_enabled", flat=True))

    Template.objects.filter(trigger__key="login", channel="webpush").delete()
    call_command("seed_notifications", verbosity=0)
    assert not Template.objects.filter(trigger__key="login", channel="webpush").exists()


@pytest.mark.django_db
def test_template_endpoints_admin_only(user_client, empty_triggers):
    assert user_client.get(MATRIX_URL).status_code == 403
    assert create(user_client, empty_triggers["login"], "email").status_code == 403
