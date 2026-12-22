"""
Scheduled inactivity triggers ("Not logged in for 1 day / 1 week", custom ones).

Run by ``manage.py check_inactivity`` or ``POST /api/cron/inactivity/`` (called every
15 minutes by GitHub Actions). Each user is notified exactly once per absence.
"""

import logging
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef
from django.utils import timezone

from .dispatcher import fire_trigger, mark_stale_queued_logs_failed
from .models import InactivityNotice, Trigger

logger = logging.getLogger(__name__)
User = get_user_model()


def run_inactivity_check(now=None) -> dict:
    now = now or timezone.now()
    checked = fired = 0
    for trigger in Trigger.objects.filter(kind=Trigger.Kind.INACTIVITY, is_active=True):
        if not trigger.inactivity_minutes:
            continue
        cutoff = now - timedelta(minutes=trigger.inactivity_minutes)
        already_notified = InactivityNotice.objects.filter(
            user=OuterRef("pk"), trigger=trigger, last_seen_snapshot=OuterRef("last_seen_at")
        )
        users = (
            User.objects.filter(
                is_active=True, last_seen_at__isnull=False, last_seen_at__lte=cutoff
            )
            .exclude(Exists(already_notified))
            .order_by("pk")
        )
        for user in users.iterator():
            checked += 1
            try:
                with transaction.atomic():
                    _, created = InactivityNotice.objects.get_or_create(
                        user=user, trigger=trigger, last_seen_snapshot=user.last_seen_at
                    )
                    if created:
                        days = max(1, (now - user.last_seen_at).days)
                        fire_trigger(trigger.key, user, {"days_inactive": str(days)}, source="cron")
                        fired += 1
            except IntegrityError:  # a concurrent run got there first
                continue
    stale = mark_stale_queued_logs_failed(now)
    logger.info("inactivity.check checked=%s fired=%s stale_failed=%s", checked, fired, stale)
    return {"checked": checked, "fired": fired}
