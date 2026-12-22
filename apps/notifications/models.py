from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models

from apps.notifications.meta import needs_approval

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


class Channel(models.TextChoices):
    WHATSAPP = "whatsapp", "WhatsApp"
    EMAIL = "email", "Email"
    WEBPUSH = "webpush", "Web Push"


CHANNELS = [Channel.WHATSAPP, Channel.EMAIL, Channel.WEBPUSH]


class WaStatus(models.TextChoices):
    DRAFT = "DRAFT"
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    PAUSED = "PAUSED"
    DISABLED = "DISABLED"


class WaCategory(models.TextChoices):
    UTILITY = "UTILITY", "Utility"
    MARKETING = "MARKETING", "Marketing"


# Required content per channel (BE-05). Used for validation and ``is_ready``.
REQUIRED_FIELDS = {
    Channel.EMAIL: ("subject", "body"),
    Channel.WHATSAPP: ("body",),
    Channel.WEBPUSH: ("title", "body"),
}


class Template(models.Model):
    """One cell of the admin table: the message a trigger sends on one channel."""

    trigger = models.ForeignKey(Trigger, on_delete=models.CASCADE, related_name="templates")
    channel = models.CharField(max_length=20, choices=Channel.choices)
    is_enabled = models.BooleanField(default=False, help_text="The on/off toggle.")

    # content (channel specific)
    subject = models.CharField(max_length=200, blank=True, null=True)  # email
    title = models.CharField(max_length=64, blank=True, null=True)  # webpush
    body = models.TextField(blank=True, default="")
    body_html = models.TextField(blank=True, null=True)  # email (optional)
    url = models.CharField(max_length=500, blank=True, null=True)  # webpush click URL

    # variables
    sample_values = models.JSONField(default=dict, blank=True)
    variable_mapping = models.JSONField(default=dict, blank=True)  # WhatsApp {"1": "first_name"}

    # WhatsApp lifecycle
    wa_name = models.CharField(max_length=512, blank=True, null=True)
    wa_language = models.CharField(max_length=10, default="en_US")
    wa_category = models.CharField(
        max_length=20, choices=WaCategory.choices, default=WaCategory.UTILITY
    )
    wa_template_id = models.CharField(max_length=64, blank=True, default="")
    wa_status = models.CharField(max_length=20, choices=WaStatus.choices, blank=True, null=True)
    wa_rejection_reason = models.TextField(blank=True, null=True)
    wa_last_synced_at = models.DateTimeField(blank=True, null=True)
    wa_version = models.PositiveIntegerField(default=1)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    class Meta:
        ordering = ["trigger__order", "trigger_id", "channel"]
        constraints = [
            models.UniqueConstraint(fields=["trigger", "channel"], name="one_template_per_cell"),
        ]

    def __str__(self) -> str:
        return f"{self.trigger.key} · {self.channel}"

    def missing_fields(self) -> list[str]:
        return [f for f in REQUIRED_FIELDS[self.channel] if not (getattr(self, f) or "").strip()]

    @property
    def is_complete(self) -> bool:
        return not self.missing_fields()

    @property
    def is_ready(self) -> bool:
        """Content complete and, for WhatsApp in template mode, approved by Meta."""
        if not self.is_complete:
            return False
        if self.channel != Channel.WHATSAPP or not needs_approval():
            return True
        return self.wa_status == WaStatus.APPROVED

    def build_wa_name(self) -> str:
        return f"{self.trigger.key}_whatsapp_v{self.wa_version}"


class NotificationLog(models.Model):
    """Every send attempt (real fire or test), including skips, so the admin sees why."""

    class Status(models.TextChoices):
        QUEUED = "queued"
        SENT = "sent"
        FAILED = "failed"
        SKIPPED = "skipped"

    class Source(models.TextChoices):
        EVENT = "event"
        CRON = "cron"
        MANUAL = "manual"
        TEST = "test"

    class SkipReason(models.TextChoices):
        TRIGGER_INACTIVE = "trigger_inactive"
        NO_TEMPLATE = "no_template"
        TEMPLATE_DISABLED = "template_disabled"
        NOT_APPROVED = "not_approved"
        INCOMPLETE = "incomplete"
        MISSING_RECIPIENT = "missing_recipient"

    trigger = models.ForeignKey(
        Trigger, on_delete=models.SET_NULL, null=True, blank=True, related_name="logs"
    )
    trigger_key = models.CharField(max_length=50)  # survives trigger deletion
    template = models.ForeignKey(
        Template, on_delete=models.SET_NULL, null=True, blank=True, related_name="logs"
    )
    channel = models.CharField(max_length=20, choices=Channel.choices, blank=True)
    user = models.ForeignKey(
        "accounts.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="notification_logs",
    )
    recipient = models.CharField(max_length=255, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.QUEUED)
    skip_reason = models.CharField(max_length=30, choices=SkipReason.choices, blank=True)
    error = models.TextField(blank=True)
    provider_message_id = models.CharField(max_length=255, blank=True)
    rendered = models.JSONField(default=dict, blank=True)
    is_test = models.BooleanField(default=False)
    source = models.CharField(max_length=10, choices=Source.choices, default=Source.EVENT)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(
                fields=["trigger", "channel", "status"], name="log_trigger_channel_status"
            ),
            models.Index(fields=["template", "is_test", "-created_at"], name="log_template_tests"),
        ]

    def __str__(self) -> str:
        return f"{self.trigger_key} · {self.channel or '-'} · {self.status}"


class InactivityNotice(models.Model):
    """
    Dedupe for inactivity triggers: one row per (user, trigger, absence). The absence
    is identified by the user's ``last_seen_at`` when it was detected, so a user who
    comes back and leaves again is notified again.
    """

    user = models.ForeignKey(
        "accounts.User", on_delete=models.CASCADE, related_name="inactivity_notices"
    )
    trigger = models.ForeignKey(
        Trigger, on_delete=models.CASCADE, related_name="inactivity_notices"
    )
    last_seen_snapshot = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "trigger", "last_seen_snapshot"], name="one_notice_per_absence"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.user_id} · {self.trigger_id} · {self.last_seen_snapshot:%Y-%m-%d %H:%M}"
