from django.db import IntegrityError, transaction
from django.db.models import Prefetch
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.exceptions import Conflict
from apps.core.permissions import IsAdmin
from apps.notifications import dispatcher
from apps.notifications.models import CHANNELS, Channel, Template, Trigger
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
    ToggleSerializer,
    TriggerSerializer,
)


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
        return Response(
            {"trigger": trigger.key, "user_id": user.pk, "log_ids": log_ids},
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

    def perform_create(self, serializer):
        try:
            with transaction.atomic():
                serializer.save(updated_by=self.request.user)
        except IntegrityError as exc:  # concurrent create of the same cell
            raise Conflict("This cell already has a template.", code="cell_taken") from exc

    def perform_update(self, serializer):
        serializer.save(updated_by=self.request.user)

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
        """Render with samples ⊕ sample_values ⊕ given context, exactly as a send would."""
        template = self.get_object()
        serializer = PreviewSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        ctx = sample_context(template.trigger, template, serializer.validated_data["context"])
        rendered = render_template(template, ctx).as_dict()
        data = {"rendered": rendered, "missing": missing_variables(template, ctx)}
        if template.channel == Channel.WHATSAPP:
            mapping, meta_body = whatsapp_mapping(template.body)
            data["variable_mapping"] = template.variable_mapping or mapping
            data["meta_body"] = meta_body
        return Response(data)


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
        triggers = Trigger.objects.order_by("order", "id").prefetch_related(
            Prefetch("templates", queryset=Template.objects.order_by())
        )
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
        return Response({"channels": [str(c) for c in CHANNELS], "rows": rows})
