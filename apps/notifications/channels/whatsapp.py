"""
WhatsApp Cloud API channel.

Plain-text mode (default, CR-01): sends the rendered body as a ``text`` message —
no Meta template or approval, but WhatsApp only delivers it inside the 24-hour
window after the recipient messaged the business number.
Template mode (BE-08): sends an approved template with positional parameters.
"""

from django.conf import settings

from apps.notifications import meta
from apps.notifications.rendering import RenderedMessage

from .base import SendResult, request_json


def normalise_number(value: str) -> str:
    """'+91 98765-43210' -> '919876543210' (Cloud API wants digits only)."""
    return "".join(ch for ch in value or "" if ch.isdigit())


class WhatsAppChannel:
    key = "whatsapp"

    def recipient_for(self, user) -> str | None:
        number = normalise_number(getattr(user, "phone_number", "") or "")
        return number or None

    def build_payload(self, recipient: str, message: RenderedMessage) -> dict:
        if not meta.needs_approval():
            return {
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "to": normalise_number(recipient),
                "type": "text",
                "text": {"preview_url": False, "body": message.body},
            }
        template = {"name": message.wa_name, "language": {"code": message.wa_language or "en_US"}}
        if message.wa_parameters:
            template["components"] = [
                {
                    "type": "body",
                    "parameters": [{"type": "text", "text": p} for p in message.wa_parameters],
                }
            ]
        return {
            "messaging_product": "whatsapp",
            "to": normalise_number(recipient),
            "type": "template",
            "template": template,
        }

    def send(self, recipient: str, message: RenderedMessage, *, tag: str) -> SendResult:
        if not meta.is_configured():
            return SendResult(
                ok=False, error="WhatsApp is not configured (access token / phone number id)."
            )
        if meta.needs_approval() and not message.wa_name:
            return SendResult(ok=False, error="Template not found — submit and sync first.")
        if not meta.needs_approval() and not (message.body or "").strip():
            return SendResult(ok=False, error="Message is empty.")
        result = request_json(
            "POST",
            meta.graph_url(f"{settings.WHATSAPP_PHONE_NUMBER_ID}/messages"),
            headers=meta.auth_headers(),
            payload=self.build_payload(recipient, message),
        )
        if result.response is None:
            return SendResult(ok=False, error=f"WhatsApp unreachable ({result.error})")
        data = result.json()
        messages = data.get("messages") or []
        if result.response.ok and messages:
            return SendResult(ok=True, provider_message_id=messages[0].get("id", ""), raw=data)
        return SendResult(
            ok=False, error=meta.error_message(data, result.response.status_code), raw=data
        )
