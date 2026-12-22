from django.contrib import admin

from .models import Trigger


@admin.register(Trigger)
class TriggerAdmin(admin.ModelAdmin):
    list_display = ["name", "key", "kind", "inactivity_minutes", "is_active", "is_system", "order"]
    list_filter = ["kind", "is_active", "is_system"]
    search_fields = ["name", "key"]
    ordering = ["order", "id"]
