from django.contrib.auth import get_user_model
from rest_framework import serializers

from apps.core.exceptions import Conflict
from apps.core.masking import mask_recipient
from apps.notifications.meta import needs_approval
from apps.notifications.models import (
    REQUIRED_FIELDS,
    Channel,
    NotificationLog,
    Template,
    Trigger,
    WaCategory,
    WaStatus,
    trigger_key_validator,
)
from apps.notifications.rendering import extract_variables, validate_variables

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


# ----------------------------------------------------------------------------- templates

CONTENT_LIMITS = {
    # channel: {field: max length}
    Channel.EMAIL: {"subject": 200},
    Channel.WHATSAPP: {"body": 1024},
    Channel.WEBPUSH: {"title": 64, "body": 240},
}
# Fields that do not belong to a channel are cleared on save so the cell stays tidy.
CHANNEL_FIELDS = {
    Channel.EMAIL: {"subject", "body", "body_html"},
    Channel.WHATSAPP: {"body", "wa_category", "wa_language"},
    Channel.WEBPUSH: {"title", "body", "url"},
}
NULLABLE_CONTENT = ("subject", "title", "body_html", "url")
# Editing any of these on a submitted WhatsApp template needs a new Meta approval.
WA_REAPPROVAL_FIELDS = ("body", "wa_category", "wa_language")


class TemplateSerializer(serializers.ModelSerializer):
    """Read + write serializer for one cell. Validation depends on ``channel``."""

    variables = serializers.SerializerMethodField()
    is_ready = serializers.BooleanField(read_only=True)
    last_test = serializers.SerializerMethodField()
    sample_values = serializers.DictField(
        child=serializers.CharField(allow_blank=True), required=False
    )

    class Meta:
        model = Template
        fields = [
            "id",
            "trigger",
            "channel",
            "is_enabled",
            "subject",
            "title",
            "body",
            "body_html",
            "url",
            "sample_values",
            "variables",
            "variable_mapping",
            "wa_name",
            "wa_language",
            "wa_category",
            "wa_status",
            "wa_rejection_reason",
            "wa_last_synced_at",
            "wa_version",
            "is_ready",
            "last_test",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "is_enabled",  # changed only through /toggle/
            "variable_mapping",
            "wa_name",
            "wa_status",
            "wa_rejection_reason",
            "wa_last_synced_at",
            "wa_version",
            "updated_at",
        ]
        extra_kwargs = {
            "subject": {"allow_blank": True, "allow_null": True, "required": False},
            "title": {"allow_blank": True, "allow_null": True, "required": False},
            "body": {"allow_blank": True, "required": False},
            "body_html": {"allow_blank": True, "allow_null": True, "required": False},
            "url": {"allow_blank": True, "allow_null": True, "required": False},
            "wa_category": {"required": False},
            "wa_language": {"required": False},
        }
        # The one-template-per-cell rule is reported as 409 cell_taken in create(),
        # not as DRF's generic 400 unique-together error.
        validators = []

    def get_variables(self, obj) -> list[str]:
        return extract_variables(obj.subject, obj.title, obj.body, obj.body_html)

    def get_last_test(self, obj):
        if hasattr(obj, "last_test_log"):  # pre-attached by the matrix (no N+1)
            log = obj.last_test_log
        elif obj.pk:
            log = obj.logs.filter(is_test=True).order_by("-created_at", "-id").first()
        else:
            log = None
        if log is None:
            return None
        return {"status": log.status, "at": log.created_at, "error": log.error or None}

    # --- validation -----------------------------------------------------------
    def validate(self, attrs):
        instance = self.instance
        if instance is not None:
            for field in ("trigger", "channel"):
                if field in attrs and attrs[field] != getattr(instance, field):
                    raise serializers.ValidationError(
                        {field: ["A template can't move to another cell."]}
                    )
        elif "trigger" not in attrs or "channel" not in attrs:
            missing = [f for f in ("trigger", "channel") if f not in attrs]
            raise serializers.ValidationError({f: ["This field is required."] for f in missing})

        channel = attrs.get("channel") or instance.channel
        trigger = attrs.get("trigger") or instance.trigger

        # strip text and normalise blanks to None for nullable fields
        for field in ("subject", "title", "body", "body_html", "url"):
            if field in attrs and isinstance(attrs[field], str):
                attrs[field] = attrs[field].strip()
                if field in NULLABLE_CONTENT and not attrs[field]:
                    attrs[field] = None
        for field in NULLABLE_CONTENT + ("body",):
            if field in attrs and field not in CHANNEL_FIELDS[channel]:
                attrs.pop(field)

        def value(field):
            if field in attrs:
                return attrs[field]
            return getattr(instance, field, None) if instance else None

        errors: dict[str, list[str]] = {}
        for field in REQUIRED_FIELDS[channel]:
            if not (value(field) or "").strip():
                errors.setdefault(field, []).append("This field is required.")
        for field, limit in CONTENT_LIMITS[channel].items():
            text = value(field) or ""
            if len(text) > limit:
                errors.setdefault(field, []).append(
                    f"Keep this to {limit} characters or fewer (currently {len(text)})."
                )
        url = value("url")
        if (
            channel == Channel.WEBPUSH
            and url
            and not (url.startswith("/") or url.startswith("https://") or url.startswith("http://"))
        ):
            errors.setdefault("url", []).append("Use a full URL (https://…) or a path like /shop.")
        if errors:
            raise serializers.ValidationError(errors)

        self.validate_content_variables(trigger, channel, attrs, value)
        return attrs

    def validate_content_variables(self, trigger, channel, attrs, value):
        """Unknown ``{{variables}}`` for this trigger or broken braces -> field errors."""
        fields = ("subject", "title", "body", "body_html", "url")
        validate_variables(trigger, {f: value(f) for f in fields if f in CHANNEL_FIELDS[channel]})

    # --- persistence ----------------------------------------------------------
    def create(self, validated_data):
        trigger, channel = validated_data["trigger"], validated_data["channel"]
        if Template.objects.filter(trigger=trigger, channel=channel).exists():
            raise Conflict(
                f"{trigger.name} already has a {Channel(channel).label} template. Edit it instead.",
                code="cell_taken",
            )
        validated_data["is_enabled"] = False  # admin turns it on after a successful test
        if channel == Channel.WHATSAPP:
            validated_data["wa_status"] = WaStatus.DRAFT
            validated_data.setdefault("wa_category", WaCategory.UTILITY)
            template = Template(**validated_data)
            template.wa_name = template.build_wa_name()
            template.save()
            return template
        return super().create(validated_data)

    def update(self, instance, validated_data):
        if (
            instance.channel == Channel.WHATSAPP
            and needs_approval()
            and instance.wa_status != WaStatus.DRAFT
        ):
            changed = any(
                f in validated_data and validated_data[f] != getattr(instance, f)
                for f in WA_REAPPROVAL_FIELDS
            )
            if changed:
                # Approved Meta templates can't be edited freely: the next submit
                # registers a new version under a new name.
                instance.wa_status = WaStatus.DRAFT
                instance.wa_version += 1
                instance.wa_template_id = ""
                instance.wa_rejection_reason = None
                instance.wa_name = instance.build_wa_name()
        return super().update(instance, validated_data)


class ToggleSerializer(serializers.Serializer):
    is_enabled = serializers.BooleanField()


class PreviewSerializer(serializers.Serializer):
    context = serializers.DictField(
        child=serializers.CharField(allow_blank=True), required=False, default=dict
    )


class TestSendSerializer(serializers.Serializer):
    to = serializers.CharField(required=False, allow_blank=True, max_length=255)
    context = serializers.DictField(
        child=serializers.CharField(allow_blank=True), required=False, default=dict
    )


class NotificationLogSerializer(serializers.ModelSerializer):
    trigger_name = serializers.SerializerMethodField()
    user_email = serializers.SerializerMethodField()
    recipient = serializers.SerializerMethodField()
    skip_reason = serializers.SerializerMethodField()
    error = serializers.SerializerMethodField()

    class Meta:
        model = NotificationLog
        fields = [
            "id",
            "trigger_key",
            "trigger_name",
            "channel",
            "user_email",
            "recipient",
            "status",
            "skip_reason",
            "error",
            "provider_message_id",
            "is_test",
            "source",
            "rendered",
            "created_at",
            "sent_at",
        ]

    def get_trigger_name(self, obj) -> str:
        return obj.trigger.name if obj.trigger_id else obj.trigger_key

    def get_user_email(self, obj) -> str | None:
        return obj.user.email if obj.user_id else None

    def get_recipient(self, obj) -> str:
        return mask_recipient(obj.recipient, obj.channel)

    def get_skip_reason(self, obj) -> str | None:
        return obj.skip_reason or None

    def get_error(self, obj) -> str | None:
        return obj.error or None
