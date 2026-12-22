from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.core.validators import RegexValidator
from django.db import models

phone_validator = RegexValidator(
    regex=r"^\+[1-9]\d{7,14}$",
    message="Enter the phone number in international format, e.g. +919876543210.",
)


# OneSignal external_id = "user_<pk>" (see User.push_external_id).
PUSH_EXTERNAL_ID_PREFIX = "user_"


class UserManager(BaseUserManager):
    use_in_migrations = True

    def _create_user(self, email, password, **extra_fields):
        if not email:
            raise ValueError("An email address is required.")
        email = self.normalize_email(email).lower()
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        if not extra_fields["is_staff"] or not extra_fields["is_superuser"]:
            raise ValueError("Superuser must have is_staff=True and is_superuser=True.")
        return self._create_user(email, password, **extra_fields)


class User(AbstractUser):
    """
    Email-login user. Holds the contact data each notification channel needs:

    * Email    -> ``email``
    * WhatsApp -> ``phone_number`` (E.164)
    * Web Push -> OneSignal external_id = ``user_<id>`` (+ ``push_subscription_id`` for test sends)
    """

    username = None
    email = models.EmailField("email address", unique=True)
    phone_number = models.CharField(
        max_length=16,
        blank=True,
        validators=[phone_validator],
        help_text="E.164 format, e.g. +919876543210. Must be in the WhatsApp test list.",
    )
    last_seen_at = models.DateTimeField(null=True, blank=True, db_index=True)
    push_subscription_id = models.CharField(max_length=64, blank=True)

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS: list[str] = []

    objects = UserManager()

    class Meta:
        ordering = ["id"]

    def __str__(self) -> str:
        return self.email

    @property
    def whatsapp_number(self) -> str:
        """Digits only, as required by the WhatsApp Cloud API ``to`` field."""
        return self.phone_number.lstrip("+")

    @property
    def push_external_id(self) -> str:
        """
        OneSignal external_id linked from the browser via OneSignal.login().

        Namespaced because OneSignal blocks some external ids outright ("1", "0",
        "-1", "NA", "null", ...): a bare primary key would fail for user #1.
        """
        return f"{PUSH_EXTERNAL_ID_PREFIX}{self.pk}"
