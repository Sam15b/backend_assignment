"""
Placeholder parsing (``{{first_name}}``), validation and rendering.

Admins write readable named placeholders. WhatsApp needs positional ones
(``{{1}}``), so ``whatsapp_mapping`` converts between the two.
"""

import difflib
import re
from dataclasses import asdict, dataclass, field

from django.conf import settings
from django.utils import timezone
from django.utils.html import escape, linebreaks, urlize
from rest_framework.exceptions import ValidationError

from .meta import needs_approval
from .registry import variables_for

VAR_RE = re.compile(r"\{\{\s*([a-z_][a-z0-9_]*)\s*\}\}")
# What is left after removing valid placeholders must not look like a broken one.
MALFORMED_RE = re.compile(r"\{\{|\}\}|\{\s*[A-Za-z_][\w ]*\}")


def extract_variables(*texts: str | None) -> list[str]:
    """Variable names in order of first appearance, de-duplicated."""
    seen: dict[str, None] = {}
    for text in texts:
        for match in VAR_RE.finditer(text or ""):
            seen.setdefault(match[1], None)
    return list(seen)


# ----------------------------------------------------------------------------- validation


def variable_errors(trigger, text: str | None) -> list[str]:
    """Human-readable problems with the placeholders in ``text`` (empty = fine)."""
    if not text:
        return []
    errors: list[str] = []
    allowed = variables_for(trigger)

    leftover = VAR_RE.sub("", text)
    bad = MALFORMED_RE.search(leftover)
    if bad:
        start = max(bad.start() - 10, 0)
        snippet = leftover[start : bad.end() + 10].strip()
        errors.append(
            f"Malformed placeholder near “{snippet}”. Write variables as {{{{variable_name}}}} "
            "using lowercase letters and underscores."
        )

    for name in extract_variables(text):
        if name not in allowed:
            close = difflib.get_close_matches(name, allowed, n=1)
            hint = f" Did you mean {{{{{close[0]}}}}}?" if close else ""
            allowed_list = ", ".join(sorted(allowed))
            errors.append(
                f"Unknown variable {{{{{name}}}}} for {trigger.name}.{hint} "
                f"Allowed: {allowed_list}."
            )
    return errors


def validate_variables(trigger, texts: dict[str, str | None]) -> None:
    """Raise a DRF ValidationError keyed by field for any placeholder problem."""
    errors = {f: errs for f, text in texts.items() if (errs := variable_errors(trigger, text))}
    if errors:
        raise ValidationError(errors)


# ----------------------------------------------------------------------------- context


def now_label() -> str:
    return timezone.localtime().strftime("%d %b %Y, %H:%M")


def build_context(trigger, user, extra: dict | None = None) -> dict[str, str]:
    """Values for every variable of ``trigger``, resolved for ``user`` (fallbacks applied)."""
    extra = {k: "" if v is None else str(v) for k, v in (extra or {}).items()}
    ctx = {"event_time": now_label(), **extra}
    values = {
        k: (var.resolve(user, ctx) or var.fallback) for k, var in variables_for(trigger).items()
    }
    return {**extra, **values}


def sample_context(
    trigger, template=None, overrides: dict | None = None, *, user=None
) -> dict[str, str]:
    """
    Values for previews and test sends, in increasing priority:

    registry samples ⊕ the real values of ``user`` (the admin sending the test: name,
    email, the current time) ⊕ template.sample_values ⊕ overrides. Blank values fall
    back to the variable's fallback.
    """
    variables = variables_for(trigger)
    ctx = {k: var.sample_text for k, var in variables.items()}
    if user is not None:
        ctx["event_time"] = now_label()
        for key, var in variables.items():
            if var.resolver is None:
                continue  # fire-time values (order id, reset link) keep their samples
            value = var.resolve(user, ctx)
            if value:
                ctx[key] = value
    if template is not None:
        ctx.update({k: str(v) for k, v in (template.sample_values or {}).items() if v})
    ctx.update({k: "" if v is None else str(v) for k, v in (overrides or {}).items()})
    for key, var in variables.items():
        if not ctx.get(key):
            ctx[key] = var.fallback
    return ctx


# ----------------------------------------------------------------------------- rendering


def render(text: str | None, ctx: dict, *, html: bool = False) -> str:
    """Replace placeholders. HTML mode escapes values (names are user input)."""
    if not text:
        return ""

    def sub(match):
        value = str(ctx.get(match[1], ""))
        return escape(value) if html else value

    return VAR_RE.sub(sub, text)


def text_to_html(text: str) -> str:
    """Plain text -> safe HTML paragraphs with clickable links."""
    return linebreaks(urlize(text, autoescape=True), autoescape=False)


def absolute_url(url: str) -> str:
    if url.startswith("/"):
        return f"{settings.FRONTEND_URL}{url}"
    return url


@dataclass
class RenderedMessage:
    """Exactly what a channel sends. Stored on the NotificationLog as a snapshot."""

    body: str = ""
    subject: str | None = None
    title: str | None = None
    body_html: str | None = None
    url: str | None = None
    # WhatsApp
    wa_name: str | None = None
    wa_language: str | None = None
    wa_parameters: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {k: v for k, v in asdict(self).items() if v not in (None, [], "")}


def whatsapp_mapping(body: str) -> tuple[dict[str, str], str]:
    """
    Named -> positional, e.g. ``"{{site_name}} hi {{first_name}} {{site_name}}"`` ->
    ``({"1": "site_name", "2": "first_name"}, "{{1}} hi {{2}} {{1}}")``.
    """
    names = extract_variables(body)
    mapping = {str(i + 1): name for i, name in enumerate(names)}
    meta_body = VAR_RE.sub(lambda m: f"{{{{{names.index(m[1]) + 1}}}}}", body)
    return mapping, meta_body


def whatsapp_parameters(mapping: dict[str, str], ctx: dict) -> list[str]:
    # Meta rejects empty parameter text, so never send "".
    return [str(ctx.get(mapping[str(i)], "")).strip() or "-" for i in range(1, len(mapping) + 1)]


def render_template(template, ctx: dict) -> RenderedMessage:
    channel = template.channel
    if channel == "email":
        body = render(template.body, ctx)
        html = render(template.body_html, ctx, html=True) if template.body_html else None
        return RenderedMessage(
            subject=render(template.subject, ctx),
            body=body,
            body_html=html or text_to_html(body),
        )
    if channel == "webpush":
        url = render(template.url, ctx) if template.url else settings.FRONTEND_URL
        return RenderedMessage(
            title=render(template.title, ctx),
            body=render(template.body, ctx),
            url=absolute_url(url),
        )
    # whatsapp, plain-text mode (CR-01): the filled-in body is the whole message.
    if not needs_approval():
        return RenderedMessage(body=render(template.body, ctx))
    # whatsapp, template mode: use the mapping stored at submit time so an approved
    # Meta template always gets its parameters in the order it was approved with.
    mapping = template.variable_mapping or whatsapp_mapping(template.body)[0]
    return RenderedMessage(
        body=render(template.body, ctx),
        wa_name=template.wa_name,
        wa_language=template.wa_language,
        wa_parameters=whatsapp_parameters(mapping, ctx),
    )


def missing_variables(template, ctx: dict) -> list[str]:
    names = extract_variables(template.subject, template.title, template.body, template.body_html)
    return [n for n in names if not ctx.get(n)]
