"""Settings for pytest and CI. Never talks to real providers."""

from .base import *  # noqa: F403

DEBUG = False
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
EMAIL_PROVIDER = "console"
NOTIFICATION_SYNC = True
CRON_SECRET = "test-cron-secret"
PROVIDER_RETRY_BACKOFF_SECONDS = 0
REST_FRAMEWORK = {
    **REST_FRAMEWORK,  # noqa: F405
    "DEFAULT_THROTTLE_CLASSES": [],
}
