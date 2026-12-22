from django.contrib.auth import get_user_model
from rest_framework import serializers

from apps.notifications.models import Trigger, trigger_key_validator

User = get_user_model()


class TriggerSerializer(serializers.ModelSerializer):
    key = serializers.CharField(max_length=50, validators=[trigger_key_validator])

    class Meta:
        model = Trigger
        fields = [
            "id",
            "key",
            "name",
            "description",
            "kind",
            "inactivity_minutes",
            "is_active",
            "is_system",
            "order",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "is_system", "created_at", "updated_at"]

    def validate_key(self, value: str) -> str:
        qs = Trigger.objects.filter(key=value)
        if self.instance is not None:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("A trigger with this key already exists.")
        return value

    def validate(self, attrs):
        instance = self.instance
        if instance is not None and instance.is_system:
            for field in ("key", "kind"):
                if field in attrs and attrs[field] != getattr(instance, field):
                    raise serializers.ValidationError(
                        {field: [f"The {field} of a built-in trigger cannot be changed."]}
                    )

        kind = attrs.get("kind", getattr(instance, "kind", Trigger.Kind.EVENT))
        minutes = attrs.get("inactivity_minutes", getattr(instance, "inactivity_minutes", None))
        if kind == Trigger.Kind.INACTIVITY and not minutes:
            raise serializers.ValidationError(
                {"inactivity_minutes": ["Required for inactivity triggers (e.g. 1440 = 1 day)."]}
            )
        if kind == Trigger.Kind.EVENT:
            attrs["inactivity_minutes"] = None
        return attrs

    def create(self, validated_data):
        validated_data["is_system"] = False
        if "order" not in validated_data:
            last = Trigger.objects.order_by("-order").values_list("order", flat=True).first()
            validated_data["order"] = (last or 0) + 1
        return super().create(validated_data)


class FireTriggerSerializer(serializers.Serializer):
    user_id = serializers.PrimaryKeyRelatedField(
        queryset=User.objects.filter(is_active=True), required=False, source="user"
    )
