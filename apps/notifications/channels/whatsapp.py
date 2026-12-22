"""WhatsApp Cloud API channel: sends an approved template to a phone number."""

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
        if not message.wa_name:
            return SendResult(ok=False, error="Template not found — submit and sync first.")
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
