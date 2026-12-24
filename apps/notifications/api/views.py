import logging
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import OuterRef, Prefetch, Subquery
from django.utils import timezone
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.core.exceptions import Conflict
from apps.core.masking import mask_recipient
from apps.core.permissions import IsAdmin
from apps.notifications import dispatcher, whatsapp_templates
from apps.notifications.meta import needs_approval
from apps.notifications.models import (
    CHANNELS,
    Channel,
    NotificationLog,
    Template,
    Trigger,
    WaStatus,
)
from apps.notifications.registry import COMMON, describe, specific_variables_for
from apps.notifications.rendering import (
    missing_variables,
    render_template,
    sample_context,
    whatsapp_mapping,
)

from .serializers import (
    FireTriggerSerializer,
    PreviewSerializer,
    TemplateSerializer,
    TestSendSerializer,
    ToggleSerializer,
    TriggerSerializer,
)

logger = logging.getLogger(__name__)
AUTO_SYNC_AFTER = timedelta(seconds=60)


class TriggerViewSet(viewsets.ModelViewSet):
    """Admin CRUD for trigger rows, plus a manual "Fire now" for testing."""

    permission_classes = [IsAdmin]
    serializer_class = TriggerSerializer
    queryset = Trigger.objects.order_by("order", "id")
    pagination_class = None
    http_method_names = ["get", "post", "patch", "delete", "options"]

    def perform_destroy(self, instance):
        if instance.is_system:
            raise Conflict(
                "Built-in triggers can't be deleted. Switch the row off instead.",
                code="system_trigger",
            )
        instance.delete()

    @action(detail=True, methods=["post"])
    def fire(self, request, pk=None):
        trigger = self.get_object()
        serializer = FireTriggerSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.validated_data.get("user") or request.user

        context = {}
        if trigger.kind == Trigger.Kind.INACTIVITY:
            context["days_inactive"] = str(max(1, (trigger.inactivity_minutes or 0) // 1440))

        log_ids = dispatcher.fire_trigger(trigger.key, user, context, source="manual")
        logs = NotificationLog.objects.filter(pk__in=log_ids).order_by("id")
        results = [
            {
                "log_id": log.pk,
                "channel": log.channel,
                "status": log.status,
                "skip_reason": log.skip_reason or None,
                "error": log.error or None,
            }
            for log in logs
        ]
        return Response(
            {"trigger": trigger.key, "user_id": user.pk, "log_ids": log_ids, "results": results},
            status=status.HTTP_200_OK,
        )


def template_queryset():
    """Templates with whatever the read serializer needs, without N+1 queries."""
    return Template.objects.select_related("trigger")


class TemplateViewSet(
    mixins.CreateModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """One cell of the matrix: create, edit, delete, toggle (+ preview/test/WhatsApp later)."""

    permission_classes = [IsAdmin]
    serializer_class = TemplateSerializer
    http_method_names = ["get", "post", "patch", "delete", "options"]

    def get_queryset(self):
        return template_queryset()

    def get_throttles(self):
        if self.action == "test":
            # 10 test sends/min per admin protects the free provider quotas.
            self.throttle_scope = "test_send"
            return [ScopedRateThrottle()]
        return super().get_throttles()

    def perform_create(self, serializer):
        try:
            with transaction.atomic():
                serializer.save(updated_by=self.request.user)
        except IntegrityError as exc:  # concurrent create of the same cell
            raise Conflict("This cell already has a template.", code="cell_taken") from exc

    def perform_update(self, serializer):
        serializer.save(updated_by=self.request.user)

    def perform_destroy(self, instance):
        submitted = instance.wa_template_id or instance.wa_status not in (None, WaStatus.DRAFT)
        if instance.channel == Channel.WHATSAPP and submitted and needs_approval():
            whatsapp_templates.delete_on_meta(instance.wa_name)  # best effort
        instance.delete()

    def _whatsapp_template(self) -> Template:
        template = self.get_object()
        if template.channel != Channel.WHATSAPP:
            raise Conflict("Only WhatsApp templates need Meta approval.", code="not_whatsapp")
        if not needs_approval():
            raise Conflict(
                "Not needed: WhatsApp is sending plain text messages (no Meta approval).",
                code="whatsapp_text_mode",
            )
        return template

    @action(detail=True, methods=["post"], url_path="whatsapp/submit", url_name="whatsapp-submit")
    def whatsapp_submit(self, request, pk=None):
        template = whatsapp_templates.submit(self._whatsapp_template())
        return Response(self.get_serializer(template).data)

    @action(detail=True, methods=["post"], url_path="whatsapp/sync", url_name="whatsapp-sync")
    def whatsapp_sync(self, request, pk=None):
        template = whatsapp_templates.sync(self._whatsapp_template())
        return Response(self.get_serializer(template).data)

    @action(detail=True, methods=["post"])
    def toggle(self, request, pk=None):
        template = self.get_object()
        serializer = ToggleSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        template.is_enabled = serializer.validated_data["is_enabled"]
        template.updated_by = request.user
        # Only the flag changes: no content re-validation, no WhatsApp re-approval.
        template.save(update_fields=["is_enabled", "updated_by", "updated_at"])
        return Response(self.get_serializer(template).data)

    @action(detail=True, methods=["post"])
    def preview(self, request, pk=None):
        """Render as a test send would: samples ⊕ my real values ⊕ sample_values ⊕ context."""
        template = self.get_object()
        serializer = PreviewSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        ctx = sample_context(
            template.trigger,
            template,
            serializer.validated_data["context"],
            user=request.user,
        )
        rendered = render_template(template, ctx).as_dict()
        data = {"rendered": rendered, "missing": missing_variables(template, ctx)}
        if template.channel == Channel.WHATSAPP and needs_approval():
            mapping, meta_body = whatsapp_mapping(template.body)
            data["variable_mapping"] = template.variable_mapping or mapping
            data["meta_body"] = meta_body
        return Response(data)

    @action(detail=True, methods=["post"])
    def test(self, request, pk=None):
        """Send this template to me now (ignores the toggle). Provider errors are 200 failed."""
        template = self.get_object()
        serializer = TestSendSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        log = dispatcher.send_test_message(
            template,
            request.user,
            to=serializer.validated_data.get("to"),
            context=serializer.validated_data["context"],
        )
        return Response(
            {
                "log_id": log.pk,
                "status": log.status,
                "provider_message_id": log.provider_message_id or None,
                "error": log.error or None,
                "recipient": mask_recipient(log.recipient, log.channel),
                "rendered": log.rendered,
            }
        )


class VariablesView(APIView):
    """Which variables each trigger offers (for the editor's variable picker)."""

    permission_classes = [IsAdmin]

    def get(self, request):
        triggers = Trigger.objects.order_by("order", "id")
        return Response(
            {
                "common": describe(COMMON),
                "by_trigger": {t.key: describe(specific_variables_for(t)) for t in triggers},
            }
        )


class NotificationMatrixView(APIView):
    """The whole Notification Settings screen in one call: rows = triggers, columns = channels."""

    permission_classes = [IsAdmin]

    def get(self, request):
        latest_test = (
            NotificationLog.objects.filter(template=OuterRef("pk"), is_test=True)
            .order_by("-created_at", "-id")
            .values("pk")[:1]
        )
        templates_qs = Template.objects.order_by().annotate(last_test_id=Subquery(latest_test))
        triggers = list(
            Trigger.objects.order_by("order", "id").prefetch_related(
                Prefetch("templates", queryset=templates_qs)
            )
        )
        if needs_approval():
            self.auto_sync_pending(triggers)
        self.attach_last_tests(triggers)
        rows = []
        for trigger in triggers:
            by_channel = {tpl.channel: tpl for tpl in trigger.templates.all()}
            rows.append(
                {
                    "trigger": TriggerSerializer(trigger).data,
                    "cells": {
                        channel: (
                            TemplateSerializer(by_channel[channel]).data
                            if channel in by_channel
                            else None
                        )
                        for channel in CHANNELS
                    },
                }
            )
        return Response(
            {
                "channels": [str(c) for c in CHANNELS],
                "whatsapp_mode": settings.WHATSAPP_SEND_MODE,
                "rows": rows,
            }
        )

    @staticmethod
    def attach_last_tests(triggers):
        templates = [tpl for t in triggers for tpl in t.templates.all()]
        ids = [tpl.last_test_id for tpl in templates if tpl.last_test_id]
        logs = NotificationLog.objects.in_bulk(ids) if ids else {}
        for tpl in templates:
            tpl.last_test_log = logs.get(tpl.last_test_id)

    @staticmethod
    def auto_sync_pending(triggers):
        """Refresh PENDING WhatsApp templates not synced in the last minute (cheap GETs)."""
        cutoff = timezone.now() - AUTO_SYNC_AFTER
        for trigger in triggers:
            for tpl in trigger.templates.all():
                stale = tpl.wa_last_synced_at is None or tpl.wa_last_synced_at < cutoff
                if tpl.wa_status == WaStatus.PENDING and tpl.wa_template_id and stale:
                    tpl.trigger = trigger
                    try:
                        whatsapp_templates.sync(tpl)
                    except Exception:  # noqa: BLE001 - the manual Sync button reports errors
                        logger.warning("whatsapp.auto_sync_failed template=%s", tpl.pk)
