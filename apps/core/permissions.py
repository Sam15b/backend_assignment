import hmac

from django.conf import settings
from rest_framework.permissions import BasePermission


class IsAdmin(BasePermission):
    """Authenticated staff users only (the notification admin panel)."""

    message = "Admins only."

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.is_staff)


class HasCronSecret(BasePermission):
    """Scheduler calls (GitHub Actions / cron-job.org) authenticate with X-Cron-Secret."""

    message = "Invalid cron secret."

    def has_permission(self, request, view):
        expected = settings.CRON_SECRET
        provided = request.headers.get("X-Cron-Secret", "")
        return bool(expected) and hmac.compare_digest(provided, expected)
