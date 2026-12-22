"""Mask recipients before they leave the API (logs, test-send results)."""


def mask_email(value: str) -> str:
    local, sep, domain = value.partition("@")
    if not sep:
        return mask_generic(value)
    return f"{local[:1]}***@{domain}"


def mask_phone(value: str) -> str:
    digits = "".join(ch for ch in value if ch.isdigit())
    if len(digits) <= 6:
        return "*" * len(digits)
    return f"+{digits[:2]}{'*' * (len(digits) - 6)}{digits[-4:]}"


def mask_generic(value: str) -> str:
    if len(value) <= 6:
        return value
    return f"…{value[-6:]}"


def mask_recipient(value: str | None, channel: str) -> str:
    if not value:
        return ""
    if channel == "email":
        return mask_email(value)
    if channel == "whatsapp":
        return mask_phone(value)
    if channel == "webpush":
        if value.startswith("sub:"):
            return f"browser {mask_generic(value[4:])}"
        # OneSignal external_id = "user_<id>" (older logs hold the bare id)
        return f"user #{value.removeprefix('user_')}"
    return mask_generic(value)
