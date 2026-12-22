from django.core.management.base import BaseCommand
from django.db import transaction

from apps.notifications.models import Trigger
from apps.notifications.seed import DEFAULT_TRIGGERS


class Command(BaseCommand):
    help = (
        "Create the default notification triggers. Safe to run on every deploy: existing rows "
        "keep the admin's edits (name, description, on/off), only is_system is enforced."
    )

    @transaction.atomic
    def handle(self, *args, **options):
        created_count = 0
        for order, spec in enumerate(DEFAULT_TRIGGERS, start=1):
            defaults = {**spec, "order": order, "is_system": True}
            defaults.pop("key")
            trigger, created = Trigger.objects.get_or_create(key=spec["key"], defaults=defaults)
            if created:
                created_count += 1
            elif not trigger.is_system:
                trigger.is_system = True
                trigger.save(update_fields=["is_system", "updated_at"])

        self.stdout.write(
            self.style.SUCCESS(
                f"Triggers ready: {Trigger.objects.count()} total, {created_count} created."
            )
        )
