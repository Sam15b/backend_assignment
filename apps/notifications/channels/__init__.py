"""Channel registry: ``get_channel("email")`` returns the configured implementation."""

from .base import SendResult
from .email import get_email_channel
from .webpush import WebPushChannel
from .whatsapp import WhatsAppChannel


def get_channel(key: str):
    if key == "email":
        return get_email_channel()
    if key == "whatsapp":
        return WhatsAppChannel()
    if key == "webpush":
        return WebPushChannel()
    raise KeyError(f"Unknown channel {key!r}")


__all__ = ["SendResult", "get_channel"]
