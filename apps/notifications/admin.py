from django.contrib import admin

from .models import NotificationLog, Template, Trigger


@admin.register(Trigger)
class TriggerAdmin(admin.ModelAdmin):
    list_display = ["name", "key", "kind", "inactivity_minutes", "is_active", "is_system", "order"]
    list_filter = ["kind", "is_active", "is_system"]
    search_fields = ["name", "key"]
    ordering = ["order", "id"]


@admin.register(Template)
class TemplateAdmin(admin.ModelAdmin):
    list_display = ["trigger", "channel", "is_enabled", "wa_status", "updated_at"]
    list_filter = ["channel", "is_enabled", "wa_status", "trigger"]
    search_fields = ["subject", "title", "body", "wa_name"]
    raw_id_fields = ["updated_by"]


@admin.register(NotificationLog)
class NotificationLogAdmin(admin.ModelAdmin):
    """Read-only fallback view of every send attempt."""

    list_display = [
        "created_at",
        "trigger_key",
        "channel",
        "user",
        "status",
        "skip_reason",
        "is_test",
    ]
    list_filter = ["status", "channel", "is_test", "source", "trigger_key"]
    search_fields = ["user__email", "recipient", "provider_message_id", "error"]
    date_hierarchy = "created_at"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
