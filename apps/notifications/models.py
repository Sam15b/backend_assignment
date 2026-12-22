from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models

trigger_key_validator = RegexValidator(
    regex=r"^[a-z][a-z0-9_]{1,49}$",
    message="Use 2–50 lowercase letters, digits or underscores, starting with a letter.",
)


class Trigger(models.Model):
    """One row of the admin Notification Settings table: something that happens."""

    class Kind(models.TextChoices):
        EVENT = "event", "Event (fired by website code)"
        INACTIVITY = "inactivity", "Inactivity (fired by the scheduler)"

    key = models.SlugField(max_length=50, unique=True, validators=[trigger_key_validator])
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True)
    kind = models.CharField(max_length=20, choices=Kind.choices, default=Kind.EVENT)
    inactivity_minutes = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Required for inactivity triggers: 1440 = 1 day, 10080 = 1 week.",
    )
    is_active = models.BooleanField(default=True, help_text="Master switch for the whole row.")
    is_system = models.BooleanField(
        default=False, help_text="Seeded trigger the code depends on: key fixed, not deletable."
    )
    order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["order", "id"]

    def __str__(self) -> str:
        return self.name

    def clean(self):
        if self.kind == self.Kind.INACTIVITY and not self.inactivity_minutes:
            raise ValidationError(
                {"inactivity_minutes": "Required for inactivity triggers (e.g. 1440 for 1 day)."}
            )
        if self.kind == self.Kind.EVENT and self.inactivity_minutes:
            raise ValidationError(
                {"inactivity_minutes": "Only inactivity triggers have a time threshold."}
            )
