"""Common channel interface and a careful HTTP helper for provider APIs."""

import logging
import time
from dataclasses import dataclass, field
from typing import Protocol

import requests
from django.conf import settings

from apps.notifications.rendering import RenderedMessage

logger = logging.getLogger("apps.notifications.channels")


@dataclass
class SendResult:
    ok: bool
    provider_message_id: str = ""
    error: str = ""
    raw: dict | None = field(default=None, repr=False)  # sanitised provider response


class Channel(Protocol):
    key: str

    def recipient_for(self, user) -> str | None:
        """Where this user receives the channel, or None -> skipped: missing_recipient."""

    def send(self, recipient: str, message: RenderedMessage, *, tag: str) -> SendResult: ...


@dataclass
class HttpResult:
    response: requests.Response | None
    error: str = ""

    def json(self) -> dict:
        if self.response is None:
            return {}
        try:
            data = self.response.json()
        except ValueError:
            return {"text": self.response.text[:500]}
        return data if isinstance(data, dict) else {"data": data}


def request_json(
    method: str, url: str, *, headers: dict, payload: dict | None = None, params=None
) -> HttpResult:
    """
    Call a provider API with a timeout. Retries once on a timeout, connection error or
    5xx (never on 4xx). Never raises and never logs headers (they carry tokens).
    """
    timeout = settings.PROVIDER_TIMEOUT_SECONDS
    attempts = 2
    last_error = ""
    for attempt in range(1, attempts + 1):
        try:
            response = requests.request(
                method, url, headers=headers, json=payload, params=params, timeout=timeout
            )
        except requests.RequestException as exc:
            last_error = f"network: {exc.__class__.__name__}"
            logger.warning("provider.network_error url=%s attempt=%s", _safe(url), attempt)
        else:
            if response.status_code < 500 or attempt == attempts:
                return HttpResult(response)
            last_error = f"HTTP {response.status_code}"
            logger.warning("provider.5xx url=%s status=%s", _safe(url), response.status_code)
        if attempt < attempts:
            time.sleep(settings.PROVIDER_RETRY_BACKOFF_SECONDS)
    return HttpResult(None, last_error)


def _safe(url: str) -> str:
    return url.split("?", 1)[0]
