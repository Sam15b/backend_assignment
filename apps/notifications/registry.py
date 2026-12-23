"""
Variable registry: which ``{{placeholders}}`` each trigger provides.

Every trigger gets the COMMON variables. Some triggers add their own (a reset link,
order details) and every ``kind=inactivity`` trigger gets ``days_inactive``.
"""

from collections.abc import Callable
from dataclasses import dataclass

from django.conf import settings


@dataclass(frozen=True)
class Var:
    label: str
    resolver: Callable | None = None  # (user, ctx) -> value
    fallback: str = ""  # used when the resolved value is empty
    # Used for previews, test sends and Meta examples. A callable is evaluated on
    # each use, so samples that mirror settings (site name, URL) stay current.
    sample: str | Callable[[], str] = ""
    ctx_key: str | None = None  # value comes from the fire-time context

    @property
    def sample_text(self) -> str:
        return str(self.sample() if callable(self.sample) else self.sample)

    def resolve(self, user, ctx: dict) -> str:
        if self.ctx_key:
            value = ctx.get(self.ctx_key)
        elif self.resolver:
            value = self.resolver(user, ctx)
        else:
            value = None
        return "" if value is None else str(value)


def _user_attr(name: str) -> Callable:
    return lambda user, ctx: getattr(user, name, "") if user is not None else ""


COMMON: dict[str, Var] = {
    "first_name": Var("User first name", _user_attr("first_name"), "there", "Asha"),
    "last_name": Var("User last name", _user_attr("last_name"), "", "Sharma"),
    "email": Var("User email", _user_attr("email"), "", "asha@example.com"),
    "site_name": Var(
        "Website name", lambda u, c: settings.SITE_NAME, "", lambda: settings.SITE_NAME
    ),
    "site_url": Var(
        "Website URL", lambda u, c: settings.FRONTEND_URL, "", lambda: settings.FRONTEND_URL
    ),
    "event_time": Var("When it happened", ctx_key="event_time", sample="22 Dec 2026, 10:30"),
}

INACTIVITY_GROUP = "__inactivity__"

PER_TRIGGER: dict[str, dict[str, Var]] = {
    "password_reset": {
        "reset_link": Var(
            "Password reset link",
            ctx_key="reset_link",
            sample=lambda: f"{settings.FRONTEND_URL}/reset-password?uid=MQ&token=abc123",
        ),
    },
    "order_placed": {
        "order_id": Var("Order number", ctx_key="order_id", sample="1042"),
        "order_item": Var("What was booked", ctx_key="order_item", sample="Live Band"),
        "order_total": Var("Order total", ctx_key="order_total", sample="₹25,000"),
    },
    INACTIVITY_GROUP: {
        "days_inactive": Var(
            "Days since last visit", ctx_key="days_inactive", fallback="a few", sample="7"
        ),
    },
}


def specific_variables_for(trigger) -> dict[str, Var]:
    """Only the trigger's own variables (no COMMON)."""
    out = dict(PER_TRIGGER.get(trigger.key, {}))
    if trigger.kind == "inactivity":
        out.update(PER_TRIGGER[INACTIVITY_GROUP])
    return out


def variables_for(trigger) -> dict[str, Var]:
    return {**COMMON, **specific_variables_for(trigger)}


def describe(variables: dict[str, Var]) -> list[dict]:
    return [{"key": k, "label": v.label, "sample": v.sample_text} for k, v in variables.items()]
