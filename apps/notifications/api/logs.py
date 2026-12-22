from datetime import timedelta

from django.db.models import Count
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework import generics
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.permissions import IsAdmin
from apps.notifications.models import CHANNELS, NotificationLog

from .serializers import NotificationLogSerializer

TRUE = {"1", "true", "yes"}
FALSE = {"0", "false", "no"}


class NotificationLogListView(generics.ListAPIView):
    """
    Every send attempt, newest first. Filters: ``trigger`` (key), ``channel``,
    ``status``, ``is_test``, ``user`` (email contains), ``since`` (ISO datetime).
    """

    permission_classes = [IsAdmin]
    serializer_class = NotificationLogSerializer

    def get_queryset(self):
        qs = NotificationLog.objects.select_related("user", "trigger").order_by(
            "-created_at", "-id"
        )
        params = self.request.query_params
        if trigger := params.get("trigger"):
            qs = qs.filter(trigger_key=trigger)
        if channel := params.get("channel"):
            qs = qs.filter(channel=channel)
        if status := params.get("status"):
            qs = qs.filter(status=status)
        if (is_test := params.get("is_test", "").lower()) in TRUE | FALSE:
            qs = qs.filter(is_test=is_test in TRUE)
        if user := params.get("user"):
            qs = qs.filter(user__email__icontains=user.strip())
        if since := params.get("since"):
            parsed = parse_datetime(since)
            if parsed is None:
                raise ValidationError(
                    {"since": ["Use an ISO datetime, e.g. 2026-12-22T10:00:00Z."]}
                )
            if timezone.is_naive(parsed):
                parsed = timezone.make_aware(parsed)
            qs = qs.filter(created_at__gte=parsed)
        return qs


class NotificationLogSummaryView(APIView):
    """Counts per channel and status for the last 24 hours (header tiles)."""

    permission_classes = [IsAdmin]
    WINDOW_HOURS = 24

    def get(self, request):
        since = timezone.now() - timedelta(hours=self.WINDOW_HOURS)
        rows = (
            NotificationLog.objects.filter(created_at__gte=since)
            .exclude(channel="")
            .values("channel", "status")
            .annotate(n=Count("id"))
        )
        by_channel = {str(c): {s: 0 for s in NotificationLog.Status.values} for c in CHANNELS}
        for row in rows:
            by_channel.setdefault(row["channel"], {})[row["status"]] = row["n"]
        return Response({"window_hours": self.WINDOW_HOURS, "by_channel": by_channel})
