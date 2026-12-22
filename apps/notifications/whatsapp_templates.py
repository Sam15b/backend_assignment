"""
WhatsApp template lifecycle on Meta: submit for approval, sync status, delete.

Business-initiated WhatsApp messages must use a Meta-approved template, so the
admin writes the template in our panel and we register it with Meta here.
"""

import logging
import re

from django.conf import settings
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.core.exceptions import Conflict, ProviderError

from . import meta
from .channels.base import request_json
from .models import Template, WaStatus
from .rendering import VAR_RE, extract_variables, sample_context, whatsapp_mapping

logger = logging.getLogger(__name__)

SUBMITTABLE = {WaStatus.DRAFT, WaStatus.REJECTED}


# ----------------------------------------------------------------------------- validation


def submit_errors(body: str) -> list[str]:
    """Catch what Meta would reject, with friendlier messages and no waiting."""
    body = (body or "").strip()
    if not body:
        return ["Write the message first."]
    errors = []
    if len(body) > 1024:
        errors.append(f"WhatsApp messages can be at most 1024 characters (currently {len(body)}).")
    if re.match(r"^\s*\{\{", body):
        errors.append("Meta rejects templates that start with a variable — add text before it.")
    if re.search(r"\}\}\s*[.!?]?\s*$", body):
        errors.append(
            "Meta rejects templates that end with a variable — add text after it "
            '(a closing sentence like "See you soon!").'
        )
    if re.search(r"\n\s*\n\s*\n", body):
        errors.append("Use at most one empty line between paragraphs.")
    names = extract_variables(body)
    words = len(VAR_RE.sub(" ", body).split())
    if names and words < 2 * len(names):
        errors.append(
            "Add more text around the variables — Meta rejects templates that are mostly variables."
        )
    return errors


def validate_for_submit(template: Template) -> None:
    errors = submit_errors(template.body)
    if errors:
        raise ValidationError({"body": errors})


# ----------------------------------------------------------------------------- Meta calls


def _require_config():
    if not meta.is_configured(management=True):
        raise ProviderError(
            "WhatsApp is not configured: set WHATSAPP_ACCESS_TOKEN and "
            "WHATSAPP_BUSINESS_ACCOUNT_ID on the server.",
            code="provider_not_configured",
        )


def build_submit_payload(template: Template) -> dict:
    mapping, meta_body = whatsapp_mapping(template.body)
    component = {"type": "BODY", "text": meta_body}
    if mapping:
        ctx = sample_context(template.trigger, template)
        examples = [(ctx.get(name) or name).strip() or name for name in mapping.values()]
        component["example"] = {"body_text": [examples]}
    return {
        "name": template.wa_name,
        "language": template.wa_language,
        "category": template.wa_category,
        "components": [component],
    }


def submit(template: Template) -> Template:
    """Register the template with Meta -> PENDING (or APPROVED / REJECTED immediately)."""
    if template.wa_status not in SUBMITTABLE:
        raise Conflict(
            f"This template is {template.wa_status}. Edit it to create a new version first.",
            code="whatsapp_not_submittable",
        )
    validate_for_submit(template)
    _require_config()

    previous_name = None
    if template.wa_template_id:
        # A rejected template keeps its name on Meta: register under a new version.
        previous_name = template.wa_name
        template.wa_version += 1
        template.wa_template_id = ""
    elif template.wa_version > 1:
        previous_name = f"{template.trigger.key}_whatsapp_v{template.wa_version - 1}"
    template.wa_name = template.build_wa_name()

    payload = build_submit_payload(template)
    result = request_json(
        "POST",
        meta.graph_url(f"{settings.WHATSAPP_BUSINESS_ACCOUNT_ID}/message_templates"),
        headers=meta.auth_headers(),
        payload=payload,
    )
    if result.response is None:
        raise ProviderError(f"Meta unreachable ({result.error}). Try again.")
    data = result.json()
    if not result.response.ok or not data.get("id"):
        raise ProviderError(f"Meta: {meta.error_message(data, result.response.status_code)}")

    mapping, _ = whatsapp_mapping(template.body)
    template.wa_template_id = str(data["id"])
    template.wa_status = str(data.get("status") or WaStatus.PENDING).upper()
    template.wa_category = data.get("category") or template.wa_category
    template.wa_rejection_reason = None
    template.variable_mapping = mapping
    template.wa_last_synced_at = timezone.now()
    template.save()
    logger.info("whatsapp.submitted name=%s status=%s", template.wa_name, template.wa_status)

    if previous_name and previous_name != template.wa_name:
        delete_on_meta(previous_name)
    return template


def sync(template: Template) -> Template:
    """Pull the approval status from Meta."""
    if not template.wa_template_id and template.wa_status == WaStatus.DRAFT:
        raise Conflict("Submit the template for approval first.", code="whatsapp_not_submitted")
    _require_config()

    if template.wa_template_id:
        result = request_json(
            "GET",
            meta.graph_url(template.wa_template_id),
            headers=meta.auth_headers(),
            params={"fields": "name,status,category,rejected_reason"},
        )
        data = result.json()
    else:
        result = request_json(
            "GET",
            meta.graph_url(f"{settings.WHATSAPP_BUSINESS_ACCOUNT_ID}/message_templates"),
            headers=meta.auth_headers(),
            params={"name": template.wa_name, "fields": "id,name,status,category,rejected_reason"},
        )
        rows = result.json().get("data") or []
        data = next((r for r in rows if r.get("name") == template.wa_name), {})
        if result.response is not None and result.response.ok and not data:
            raise ProviderError("Meta: template not found — submit it again.")

    if result.response is None:
        raise ProviderError(f"Meta unreachable ({result.error}). Try again.")
    if not result.response.ok:
        raise ProviderError(
            f"Meta: {meta.error_message(result.json(), result.response.status_code)}"
        )

    status = str(data.get("status") or template.wa_status).upper()
    template.wa_status = status if status in WaStatus.values else template.wa_status
    if data.get("id"):
        template.wa_template_id = str(data["id"])
    if data.get("category"):
        template.wa_category = data["category"]
    reason = data.get("rejected_reason")
    template.wa_rejection_reason = (
        reason if template.wa_status == WaStatus.REJECTED and reason not in (None, "NONE") else None
    )
    if template.wa_status == WaStatus.REJECTED and not template.wa_rejection_reason:
        template.wa_rejection_reason = "Rejected by Meta (no reason given)."
    template.wa_last_synced_at = timezone.now()
    template.save(
        update_fields=[
            "wa_status",
            "wa_template_id",
            "wa_category",
            "wa_rejection_reason",
            "wa_last_synced_at",
            "updated_at",
        ]
    )
    return template


def delete_on_meta(name: str | None) -> bool:
    """Best effort: a failure is logged, never raised."""
    if not name or not meta.is_configured(management=True):
        return False
    result = request_json(
        "DELETE",
        meta.graph_url(f"{settings.WHATSAPP_BUSINESS_ACCOUNT_ID}/message_templates"),
        headers=meta.auth_headers(),
        params={"name": name},
    )
    ok = result.response is not None and result.response.ok
    if not ok:
        logger.warning("whatsapp.delete_failed name=%s error=%s", name, result.error or "http")
    return ok
