"""Channel registry: ``get_channel("email")`` returns the configured implementation."""

from .base import SendResult
from .email import get_email_channel


def get_channel(key: str):
    if key == "email":
        return get_email_channel()
    raise KeyError(f"Unknown channel {key!r}")


__all__ = ["SendResult", "get_channel"]
