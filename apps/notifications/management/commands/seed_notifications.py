from django.core.management.base import BaseCommand
from django.db import transaction

from apps.notifications.models import Channel, Template, Trigger, WaStatus
from apps.notifications.seed import DEFAULT_TEMPLATES, DEFAULT_TRIGGERS


class Command(BaseCommand):
    help = (
        "Create the default notification triggers (and a few starter templates). Safe to run on "
        "every deploy: existing rows keep the admin's edits, only is_system is enforced."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--with-templates",
            action="store_true",
            help="Fill every empty cell with a default template (local testing).",
        )

    @transaction.atomic
    def handle(self, *args, with_templates=False, **options):
        created_triggers = created_templates = 0
        for order, spec in enumerate(DEFAULT_TRIGGERS, start=1):
            defaults = {k: v for k, v in spec.items() if k != "key"}
            defaults.update(order=order, is_system=True)
            trigger, created = Trigger.objects.get_or_create(key=spec["key"], defaults=defaults)
            if created:
                created_triggers += 1
            elif not trigger.is_system:
                trigger.is_system = True
                trigger.save(update_fields=["is_system", "updated_at"])

            for channel in Channel.values:
                content = DEFAULT_TEMPLATES.get((trigger.key, channel))
                if not content:
                    continue
                minimal = content.get("minimal", False)
                # Starter cells appear only when the trigger is new, so an admin who
                # deletes one doesn't see it come back on the next deploy.
                if not (with_templates or (created and minimal)):
                    continue
                if Template.objects.filter(trigger=trigger, channel=channel).exists():
                    continue
                template = Template(
                    trigger=trigger,
                    channel=channel,
                    is_enabled=minimal,
                    **{k: v for k, v in content.items() if k != "minimal"},
                )
                if channel == Channel.WHATSAPP:
                    template.wa_status = WaStatus.DRAFT
                    template.wa_name = template.build_wa_name()
                template.save()
                created_templates += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"Triggers: {Trigger.objects.count()} ({created_triggers} new). "
                f"Templates: {Template.objects.count()} ({created_templates} new)."
            )
        )
