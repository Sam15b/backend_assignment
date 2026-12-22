"""
Web Push channel (OneSignal, browsers only).

Real fires target the user's OneSignal external_id (``user_<id>``, linked by the
frontend with ``OneSignal.login``). Admin test sends can target one browser with a
``sub:<subscription id>`` recipient.
"""

from django.conf import settings

from apps.notifications.rendering import RenderedMessage

from .base import SendResult, request_json

ONESIGNAL_URL = "https://api.onesignal.com/notifications"
SUBSCRIPTION_PREFIX = "sub:"
NO_SUBSCRIBER = "No subscribed browser for this user — open the site and allow notifications."


def subscription_recipient(subscription_id: str) -> str:
    return f"{SUBSCRIPTION_PREFIX}{subscription_id}"


class WebPushChannel:
    key = "webpush"

    def recipient_for(self, user) -> str | None:
        return user.push_external_id if user is not None and user.pk else None

    def build_payload(self, recipient: str, message: RenderedMessage) -> dict:
        payload = {
            "app_id": settings.ONESIGNAL_APP_ID,
            "target_channel": "push",
            "headings": {"en": message.title or settings.SITE_NAME},
            "contents": {"en": message.body},
            "web_url": message.url or settings.FRONTEND_URL,
            "chrome_web_icon": f"{settings.FRONTEND_URL}/icon-192.png",
            # Web only, per the brief: never target the mobile apps.
            "isAnyWeb": True,
            "isIos": False,
            "isAndroid": False,
        }
        if recipient.startswith(SUBSCRIPTION_PREFIX):
            payload["include_subscription_ids"] = [recipient.removeprefix(SUBSCRIPTION_PREFIX)]
        else:
            payload["include_aliases"] = {"external_id": [recipient]}
        return payload

    def send(self, recipient: str, message: RenderedMessage, *, tag: str) -> SendResult:
        if not settings.ONESIGNAL_APP_ID or not settings.ONESIGNAL_REST_API_KEY:
            return SendResult(
                ok=False, error="OneSignal is not configured (app id / REST API key)."
            )
        result = request_json(
            "POST",
            ONESIGNAL_URL,
            headers={
                "Authorization": f"Key {settings.ONESIGNAL_REST_API_KEY}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            payload=self.build_payload(recipient, message),
        )
        if result.response is None:
            return SendResult(ok=False, error=f"OneSignal unreachable ({result.error})")
        data = result.json()
        status = result.response.status_code
        if status in (401, 403):
            return SendResult(ok=False, error="OneSignal REST API key invalid.", raw=data)
        notification_id = data.get("id") or ""
        errors = data.get("errors")
        if result.response.ok and notification_id and not errors:
            return SendResult(ok=True, provider_message_id=notification_id, raw=data)
        if result.response.ok or _is_no_subscriber(errors):
            return SendResult(ok=False, error=NO_SUBSCRIBER, raw=data)
        return SendResult(ok=False, error=f"OneSignal {status}: {_first_error(errors)}", raw=data)


def _is_no_subscriber(errors) -> bool:
    if isinstance(errors, dict):
        return "invalid_aliases" in errors or "invalid_player_ids" in errors
    if isinstance(errors, list):
        return any("not subscribed" in str(e).lower() for e in errors)
    return False


def _first_error(errors) -> str:
    if isinstance(errors, list) and errors:
        return str(errors[0])
    if isinstance(errors, dict) and errors:
        return ", ".join(f"{k}: {v}" for k, v in errors.items())
    return "request failed"
