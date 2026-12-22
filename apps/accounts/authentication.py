from datetime import timedelta

from django.utils import timezone
from rest_framework_simplejwt.authentication import JWTAuthentication

# Don't write to the DB on every request: one update per user per window is
# plenty for "not logged in for 1 day / 1 week" triggers.
LAST_SEEN_WRITE_INTERVAL = timedelta(minutes=5)


class TrackingJWTAuthentication(JWTAuthentication):
    """
    JWT auth that also records ``last_seen_at``.

    Plain Django middleware runs before DRF authenticates the Bearer token, so it
    only ever sees an anonymous user. Doing it here means any authenticated API
    call (the frontend hits ``/auth/me/`` on every load) counts as a visit.
    """

    def authenticate(self, request):
        result = super().authenticate(request)
        if result is not None:
            user, _token = result
            now = timezone.now()
            if not user.last_seen_at or now - user.last_seen_at > LAST_SEEN_WRITE_INTERVAL:
                type(user).objects.filter(pk=user.pk).update(last_seen_at=now)
                user.last_seen_at = now
        return result
