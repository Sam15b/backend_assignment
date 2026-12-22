"""Cross-cutting security checks (BE-15)."""

import re
import subprocess
from pathlib import Path

import pytest
from django.urls import get_resolver
from django.urls.resolvers import URLPattern, URLResolver

ROOT = Path(__file__).resolve().parent.parent


def iter_patterns(resolver, prefix=""):
    for entry in resolver.url_patterns:
        if isinstance(entry, URLResolver):
            yield from iter_patterns(entry, prefix + str(entry.pattern))
        elif isinstance(entry, URLPattern):
            yield prefix + str(entry.pattern)


def admin_api_paths():
    paths = []
    for raw in iter_patterns(get_resolver()):
        if not raw.startswith("api/admin/") or "<format>" in raw:
            continue  # skip DRF's ".json" format-suffix duplicates
        path = re.sub(r"\(\?P<[^>]+>[^)]+\)", "1", raw)  # regex groups -> 1
        path = re.sub(r"<[^>]+>", "1", path)  # converters -> 1
        path = path.replace("^", "").replace("$", "").replace("\\.", ".")
        if "(" in path:
            continue
        paths.append("/" + path)
    return sorted(set(paths))


def test_admin_paths_discovered():
    paths = admin_api_paths()
    assert "/api/admin/notification-matrix/" in paths
    assert "/api/admin/templates/1/test/" in paths
    assert len(paths) >= 12


@pytest.mark.django_db
@pytest.mark.parametrize("path", admin_api_paths())
def test_every_admin_endpoint_forbidden_for_normal_user(user_client, path):
    for method in ("get", "post", "patch", "delete"):
        response = getattr(user_client, method)(path, {}, format="json")
        assert response.status_code in (403, 405), (method, path, response.status_code)


@pytest.mark.django_db
@pytest.mark.parametrize("path", admin_api_paths())
def test_every_admin_endpoint_requires_auth(api_client, path):
    assert api_client.get(path).status_code in (401, 405)


def test_real_http_blocked():
    import requests

    with pytest.raises(RuntimeError, match="Real HTTP"):
        requests.get("https://example.com", timeout=1)


def test_env_file_not_tracked():
    try:
        tracked = subprocess.run(
            ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout.split()
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("git not available")
    assert ".env" not in tracked
    assert ".env.example" in tracked


def test_env_example_has_no_secrets():
    secret_keys = (
        "WHATSAPP_ACCESS_TOKEN",
        "POSTMARKAPP_TOKEN",
        "BREVO_API_KEY",
        "ONESIGNAL_REST_API_KEY",
        "DJANGO_SUPERUSER_PASSWORD",
    )
    for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        key, _, value = line.partition("=")
        if key.strip() in secret_keys:
            assert value.strip() == "", f"{key} must be empty in .env.example"


def test_password_reset_link_expires_in_an_hour(settings):
    assert settings.PASSWORD_RESET_TIMEOUT == 3600
