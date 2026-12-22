from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core.exceptions import Conflict
from apps.core.permissions import IsAdmin
from apps.notifications import dispatcher
from apps.notifications.models import Trigger

from .serializers import FireTriggerSerializer, TriggerSerializer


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
