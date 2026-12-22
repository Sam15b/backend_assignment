"""
Email channel. The provider is picked by ``EMAIL_PROVIDER``:

* ``postmark`` (default in production), ``brevo`` (fallback), ``console`` (dev/tests).
"""

import logging
import uuid

from django.conf import settings
from django.template.loader import render_to_string
from django.utils.safestring import mark_safe

from apps.notifications.rendering import RenderedMessage

from .base import SendResult, request_json

logger = logging.getLogger("apps.notifications.channels")

POSTMARK_URL = "https://api.postmarkapp.com/email"
BREVO_URL = "https://api.brevo.com/v3/smtp/email"


def wrap_html(body_html: str) -> str:
    """Put the message inside the branded, inline-styled email layout."""
    if "<html" in body_html.lower():
        return body_html  # admin supplied a full document
    return render_to_string(
        "notifications/email/base.html",
        {
            "content": mark_safe(body_html),  # already escaped by the renderer
            "site_name": settings.SITE_NAME,
            "site_url": settings.FRONTEND_URL,
        },
    )


class BaseEmailChannel:
    key = "email"
    provider = "base"

    def recipient_for(self, user) -> str | None:
        return (user.email or None) if user is not None else None

    def send(self, recipient: str, message: RenderedMessage, *, tag: str) -> SendResult:
        raise NotImplementedError


class ConsoleEmailChannel(BaseEmailChannel):
    """Prints instead of sending: local development and the test suite."""

    provider = "console"

    def send(self, recipient, message, *, tag):
        logger.info(
            "email.console to=%s subject=%r tag=%s\n%s",
            recipient,
            message.subject,
            tag,
            message.body,
        )
        message_id = f"console-{uuid.uuid4()}"
        return SendResult(ok=True, provider_message_id=message_id, raw={"provider": "console"})


class PostmarkEmailChannel(BaseEmailChannel):
    provider = "postmark"

    def send(self, recipient, message, *, tag):
        if not settings.POSTMARKAPP_TOKEN or not settings.POSTMARK_FROM_EMAIL:
            return SendResult(ok=False, error="Postmark is not configured (token / from address).")
        payload = {
            "From": f"{settings.SITE_NAME} <{settings.POSTMARK_FROM_EMAIL}>",
            "To": recipient,
            "Subject": message.subject or "",
            "HtmlBody": wrap_html(message.body_html or ""),
            "TextBody": message.body,
            "MessageStream": settings.POSTMARK_MESSAGE_STREAM,
            "Tag": tag[:1000],
        }
        result = request_json(
            "POST",
            POSTMARK_URL,
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "X-Postmark-Server-Token": settings.POSTMARKAPP_TOKEN,
            },
            payload=payload,
        )
        if result.response is None:
            return SendResult(ok=False, error=f"Postmark unreachable ({result.error})")
        data = result.json()
        if result.response.ok and data.get("ErrorCode", 0) == 0:
            return SendResult(ok=True, provider_message_id=data.get("MessageID", ""), raw=data)
        code = data.get("ErrorCode", result.response.status_code)
        return SendResult(
            ok=False, error=f"Postmark {code}: {data.get('Message', 'request failed')}", raw=data
        )


class BrevoEmailChannel(BaseEmailChannel):
    provider = "brevo"

    def send(self, recipient, message, *, tag):
        if not settings.BREVO_API_KEY or not settings.BREVO_FROM_EMAIL:
            return SendResult(ok=False, error="Brevo is not configured (API key / from address).")
        payload = {
            "sender": {"email": settings.BREVO_FROM_EMAIL, "name": settings.SITE_NAME},
            "to": [{"email": recipient}],
            "subject": message.subject or "",
            "htmlContent": wrap_html(message.body_html or ""),
            "textContent": message.body,
            "tags": [tag],
        }
        result = request_json(
            "POST",
            BREVO_URL,
            headers={
                "accept": "application/json",
                "content-type": "application/json",
                "api-key": settings.BREVO_API_KEY,
            },
            payload=payload,
        )
        if result.response is None:
            return SendResult(ok=False, error=f"Brevo unreachable ({result.error})")
        data = result.json()
        if result.response.status_code in (200, 201) and data.get("messageId"):
            return SendResult(ok=True, provider_message_id=data["messageId"], raw=data)
        return SendResult(
            ok=False,
            error=f"Brevo {result.response.status_code}: {data.get('message', 'request failed')}",
            raw=data,
        )


PROVIDERS = {
    "console": ConsoleEmailChannel,
    "postmark": PostmarkEmailChannel,
    "brevo": BrevoEmailChannel,
}


def get_email_channel() -> BaseEmailChannel:
    provider = (settings.EMAIL_PROVIDER or "console").lower()
    try:
        return PROVIDERS[provider]()
    except KeyError as exc:
        raise ValueError(
            f"Unknown EMAIL_PROVIDER {provider!r}; use {', '.join(PROVIDERS)}"
        ) from exc
