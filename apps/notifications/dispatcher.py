"""
Notification dispatcher (the trigger engine).

``fire_trigger`` is the single entry point the website code calls when something
happens. The full implementation lands in BE-10; this stub keeps the call sites
(login, logout, password reset) wired from the start.
"""

import logging

logger = logging.getLogger(__name__)


def fire_trigger(
    key: str, user, context: dict | None = None, *, source: str = "event"
) -> list[int]:
    """Fire every enabled template of trigger ``key`` for ``user``. Never raises."""
    logger.info("trigger.fired key=%s user=%s source=%s", key, getattr(user, "pk", None), source)
    return []
