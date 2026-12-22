"""Shared helpers for Meta's Graph API (WhatsApp Cloud API + Business Management API)."""

from django.conf import settings

# Meta error code -> what the admin should do about it (BE-08 §5).
FRIENDLY_ERRORS = {
    190: "WhatsApp token expired — generate a new one in Meta API Setup.",
    131030: "Add this number to the test recipient list in Meta.",
    132001: "Template not found — submit and sync first.",
    132000: "Variables don't match the approved template — resubmit.",
    131047: "Use an approved template (24-hour window has closed).",
}


def graph_url(path: str) -> str:
    return f"https://graph.facebook.com/{settings.WHATSAPP_API_VERSION}/{path.lstrip('/')}"


def auth_headers() -> dict:
    return {
        "Authorization": f"Bearer {settings.WHATSAPP_ACCESS_TOKEN}",
        "Content-Type": "application/json",
    }


def is_configured(*, management: bool = False) -> bool:
    needed = [settings.WHATSAPP_ACCESS_TOKEN]
    needed.append(
        settings.WHATSAPP_BUSINESS_ACCOUNT_ID if management else settings.WHATSAPP_PHONE_NUMBER_ID
    )
    return all(needed)


def error_message(data: dict, status_code: int | None = None) -> str:
    """Turn a Graph API error body into one readable line (never includes the token)."""
    error = data.get("error") if isinstance(data, dict) else None
    if not isinstance(error, dict):
        return f"Meta returned HTTP {status_code}" if status_code else "Meta request failed"
    code = error.get("code")
    if code in FRIENDLY_ERRORS:
        return FRIENDLY_ERRORS[code]
    details = (error.get("error_data") or {}).get("details") if error.get("error_data") else None
    text = error.get("error_user_msg") or details or error.get("message") or "request failed"
    return f"{text} (code {code})" if code else text
