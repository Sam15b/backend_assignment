"""
Notification dispatcher (the trigger engine).

``fire_trigger(key, user, context)`` is the single entry point the website code
calls when something happens. For each channel it sends the cell's template only
if: the cell has a template, its toggle is on, it is ready (complete, and approved
for WhatsApp), the trigger row is active and the user has a recipient on that
channel. Every outcome, including skips, is written to ``NotificationLog``.

Sending happens off the request thread after the DB transaction commits, so a
slow provider never slows down login and a rolled-back login sends nothing.
"""

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from django.db import close_old_connections, transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.accounts.models import phone_validator
from apps.core.exceptions import Conflict

from . import meta
from .channels import get_channel
from .channels.webpush import subscription_recipient
from .channels.whatsapp import normalise_number
from .models import CHANNELS, Channel, NotificationLog, Template, Trigger, WaStatus
from .rendering import RenderedMessage, build_context, render_template, sample_context

logger = logging.getLogger(__name__)

Skip = NotificationLog.SkipReason
Status = NotificationLog.Status

_executor: ThreadPoolExecutor | None = None
_executor_lock = threading.Lock()


def get_executor() -> ThreadPoolExecutor:
    global _executor
    with _executor_lock:
        if _executor is None:
            _executor = ThreadPoolExecutor(
                max_workers=settings.NOTIFICATION_WORKERS, thread_name_prefix="notify"
            )
    return _executor


# ----------------------------------------------------------------------------- skip rules


def skip_reason(template: Template | None, recipient: str | None) -> str | None:
    if template is None:
        return Skip.NO_TEMPLATE
    if not template.is_enabled:
        return Skip.TEMPLATE_DISABLED
    if (
        template.channel == Channel.WHATSAPP
        and meta.needs_approval()
        and template.wa_status != WaStatus.APPROVED
    ):
        return Skip.NOT_APPROVED
    if not template.is_complete:
        return Skip.INCOMPLETE
    if not recipient:
        return Skip.MISSING_RECIPIENT
    return None


def log_skip(trigger, template, user, reason, channel="", *, source="event") -> int:
    log = NotificationLog.objects.create(
        trigger=trigger,
        trigger_key=trigger.key,
        template=template,
        channel=channel,
        user=user,
        status=Status.SKIPPED,
        skip_reason=reason,
        source=source,
    )
    logger.info(
        "notification.skipped trigger=%s channel=%s reason=%s log_id=%s",
        trigger.key,
        channel or "-",
        reason,
        log.pk,
    )
    return log.pk


# ----------------------------------------------------------------------------- firing


def fire_trigger(
    key: str, user, context: dict | None = None, *, source: str = "event"
) -> list[int]:
    """Fire every enabled template of trigger ``key`` for ``user``. Never raises."""
    try:
        return _fire(key, user, context or {}, source)
    except Exception:  # noqa: BLE001 - notifications must never break the caller
        logger.exception("trigger.error key=%s user=%s", key, getattr(user, "pk", None))
        return []


def _fire(key: str, user, context: dict, source: str) -> list[int]:
    trigger = Trigger.objects.filter(key=key).first()
    if trigger is None:
        logger.warning("trigger.unknown key=%s", key)
        return []
    if not trigger.is_active:
        return [log_skip(trigger, None, user, Skip.TRIGGER_INACTIVE, source=source)]

    templates = {t.channel: t for t in trigger.templates.all()}
    ctx = build_context(trigger, user, context)
    log_ids = []
    for channel in CHANNELS:
        template = templates.get(channel)
        if template is not None:
            template.trigger = trigger  # avoid a query per template
        recipient = get_channel(channel).recipient_for(user)
        reason = skip_reason(template, recipient)
        if reason:
            if reason == Skip.NO_TEMPLATE and not settings.NOTIFICATION_LOG_EMPTY_CELLS:
                continue
            log_ids.append(log_skip(trigger, template, user, reason, channel, source=source))
            continue

        log = NotificationLog.objects.create(
            trigger=trigger,
            trigger_key=trigger.key,
            template=template,
            channel=channel,
            user=user,
            recipient=recipient,
            status=Status.QUEUED,
            source=source,
            rendered=render_template(template, ctx).as_dict(),
        )
        log_ids.append(log.pk)
        schedule_delivery(log.pk)
    logger.info("trigger.fired key=%s user=%s source=%s logs=%s", key, user.pk, source, log_ids)
    return log_ids


def schedule_delivery(log_id: int) -> None:
    """Deliver after the surrounding transaction commits (immediately if there is none)."""
    if settings.NOTIFICATION_SYNC:
        transaction.on_commit(lambda: deliver(log_id))
    else:
        transaction.on_commit(lambda: get_executor().submit(_deliver_in_thread, log_id))


def _deliver_in_thread(log_id: int) -> None:
    close_old_connections()
    try:
        deliver(log_id)
    finally:
        close_old_connections()


def deliver(log_id: int) -> NotificationLog | None:
    """Send one queued log through its channel and record the result."""
    log = NotificationLog.objects.filter(pk=log_id, status=Status.QUEUED).first()
    if log is None:
        return None
    started = time.monotonic()
    try:
        result = get_channel(log.channel).send(
            log.recipient, RenderedMessage(**log.rendered), tag=log.trigger_key
        )
        ok, message_id, error = result.ok, result.provider_message_id, result.error
    except Exception as exc:  # noqa: BLE001 - one broken channel must not affect others
        logger.exception("notification.crash log_id=%s", log_id)
        ok, message_id, error = False, "", f"Internal error: {exc.__class__.__name__}"

    log.status = Status.SENT if ok else Status.FAILED
    log.provider_message_id = message_id or ""
    log.error = "" if ok else (error or "Unknown error")
    log.sent_at = timezone.now()
    log.save(update_fields=["status", "provider_message_id", "error", "sent_at"])
    logger.info(
        "notification.%s trigger=%s channel=%s log_id=%s ms=%d%s",
        log.status,
        log.trigger_key,
        log.channel,
        log.pk,
        (time.monotonic() - started) * 1000,
        f" error={log.error!r}" if not ok else "",
    )
    return log


def mark_stale_queued_logs_failed(now=None, minutes: int = 10) -> int:
    """Logs stuck in ``queued`` (worker died on a free-tier restart) become visible failures."""
    now = now or timezone.now()
    return NotificationLog.objects.filter(
        status=Status.QUEUED, created_at__lt=now - timedelta(minutes=minutes)
    ).update(status=Status.FAILED, error="worker_lost: the server restarted before sending.")


# ----------------------------------------------------------------------------- test send


def resolve_test_recipient(template: Template, admin, to: str | None) -> str:
    """Override recipient (validated) or the admin's own address for this channel."""
    channel = template.channel
    to = (to or "").strip()
    if to:
        try:
            if channel == Channel.EMAIL:
                validate_email(to)
            elif channel == Channel.WHATSAPP:
                phone_validator(to if to.startswith("+") else f"+{to}")
        except DjangoValidationError as exc:
            raise ValidationError({"to": list(exc.messages)}) from exc
        if channel == Channel.WHATSAPP:
            return normalise_number(to)
        if channel == Channel.WEBPUSH:
            return subscription_recipient(to)
        return to

    if channel == Channel.EMAIL:
        return admin.email
    if channel == Channel.WHATSAPP:
        if not admin.phone_number:
            raise ValidationError(
                {"to": ["Add your phone number in Profile (it must be in Meta's test list)."]}
            )
        return normalise_number(admin.phone_number)
    if admin.push_subscription_id:
        return subscription_recipient(admin.push_subscription_id)
    return admin.push_external_id  # any browser linked to the admin's account


def send_test_message(template: Template, admin, *, to: str | None = None, context=None):
    """
    Send one template right now, filled with the admin's own values (name, email, the
    current time) and samples for the rest, regardless of its toggle and the trigger
    row switch. In template mode WhatsApp still has to be approved by Meta.
    """
    if (
        template.channel == Channel.WHATSAPP
        and meta.needs_approval()
        and template.wa_status != WaStatus.APPROVED
    ):
        raise Conflict(
            "Submit and sync until APPROVED before testing.", code="whatsapp_not_approved"
        )
    if not template.is_complete:
        raise ValidationError(
            {f: ["Required before you can test."] for f in template.missing_fields()}
        )

    recipient = resolve_test_recipient(template, admin, to)
    ctx = sample_context(template.trigger, template, context, user=admin)
    log = NotificationLog.objects.create(
        trigger=template.trigger,
        trigger_key=template.trigger.key,
        template=template,
        channel=template.channel,
        user=admin,
        recipient=recipient,
        status=Status.QUEUED,
        is_test=True,
        source=NotificationLog.Source.TEST,
        rendered=render_template(template, ctx).as_dict(),
    )
    return deliver(log.pk)  # synchronous: the admin is waiting for the result
