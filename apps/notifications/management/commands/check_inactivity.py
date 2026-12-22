from django.core.management.base import BaseCommand

from apps.notifications.inactivity import run_inactivity_check


class Command(BaseCommand):
    help = "Fire inactivity triggers for users who have been away long enough (once per absence)."

    def handle(self, *args, **options):
        result = run_inactivity_check()
        self.stdout.write(
            self.style.SUCCESS(f"Checked {result['checked']} users, fired {result['fired']}.")
        )
