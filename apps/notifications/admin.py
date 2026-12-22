from django.contrib import admin

from .models import Template, Trigger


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
