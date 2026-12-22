"""Default triggers shipped with the app (seeded on every deploy, idempotently)."""

DEFAULT_TRIGGERS = [
    {
        "key": "login",
        "name": "Login",
        "description": "User signs in on the website.",
        "kind": "event",
    },
    {
        "key": "logout",
        "name": "Logout",
        "description": "User signs out of the website.",
        "kind": "event",
    },
    {
        "key": "inactive_1d",
        "name": "Not logged in for 1 day",
        "description": "User has not visited the website for 24 hours.",
        "kind": "inactivity",
        "inactivity_minutes": 1440,
    },
    {
        "key": "inactive_1w",
        "name": "Not logged in for 1 week",
        "description": "User has not visited the website for 7 days.",
        "kind": "inactivity",
        "inactivity_minutes": 10080,
    },
    {
        "key": "password_reset",
        "name": "Password reset",
        "description": "User asks for a password reset link.",
        "kind": "event",
    },
    {
        "key": "order_placed",
        "name": "Order placed",
        "description": "User books an artist in the shop.",
        "kind": "event",
    },
]

# Default cell content. ``minimal=True`` cells are created (and switched on) on first
# seed so login and password reset work out of the box; the rest only with
# ``seed_notifications --with-templates`` (handy locally), so the demo can still show
# creating templates from scratch.
DEFAULT_TEMPLATES = {
    ("login", "email"): {
        "minimal": True,
        "subject": "You logged in successfully",
        "body": (
            "Hi {{first_name}},\n\nYou just signed in to {{site_name}} at {{event_time}}.\n"
            "If this wasn't you, reset your password."
        ),
    },
    ("login", "webpush"): {
        "minimal": True,
        "title": "Welcome back!",
        "body": "Hi {{first_name}}, good to see you again.",
    },
    ("login", "whatsapp"): {
        "body": (
            "Hi {{first_name}}, welcome back to {{site_name}}! You signed in at {{event_time}}."
        ),
    },
    ("password_reset", "email"): {
        "minimal": True,
        "subject": "Reset your {{site_name}} password",
        "body": (
            "Hi {{first_name}},\n\nWe received a request to reset your password. "
            "Open this link to choose a new one (valid for 1 hour):\n\n{{reset_link}}\n\n"
            "If you didn't ask for this, you can ignore this email."
        ),
    },
    ("logout", "email"): {
        "subject": "You have logged out",
        "body": "Bye {{first_name}}, see you soon at {{site_name}}!",
    },
    ("logout", "webpush"): {
        "title": "See you soon 👋",
        "body": "You've logged out of {{site_name}}.",
    },
    ("logout", "whatsapp"): {
        "body": "Hi {{first_name}}, you have logged out of {{site_name}}. See you soon!",
    },
    ("inactive_1d", "email"): {
        "subject": "We miss you at {{site_name}}",
        "body": "Hi {{first_name}}, it's been a day since your last visit. Come back and say hi!",
    },
    ("inactive_1d", "webpush"): {
        "title": "We miss you",
        "body": "It's been {{days_inactive}} day, {{first_name}}. See what's new!",
    },
    ("inactive_1d", "whatsapp"): {
        "wa_category": "MARKETING",
        "body": "Hi {{first_name}}, we miss you! Come back to {{site_name}} today.",
    },
    ("inactive_1w", "email"): {
        "subject": "It's been a week, {{first_name}}",
        "body": "Hi {{first_name}}, we haven't seen you for {{days_inactive}} days. "
        "Discover new artists on {{site_name}}.",
    },
    ("inactive_1w", "webpush"): {
        "title": "Come visit us again",
        "body": "It's been {{days_inactive}} days, {{first_name}}!",
    },
    ("inactive_1w", "whatsapp"): {
        "wa_category": "MARKETING",
        "body": "Hi {{first_name}}, we miss you! Come back to {{site_name}} and see what's new.",
    },
    ("order_placed", "email"): {
        "subject": "Order #{{order_id}} confirmed",
        "body": "Hi {{first_name}},\n\nThanks for booking {{order_item}}. Total: {{order_total}}.\n"
        "We'll be in touch shortly.",
    },
    ("order_placed", "webpush"): {
        "title": "Order confirmed 🎉",
        "body": "{{order_item}} is booked. Order #{{order_id}}.",
    },
    ("order_placed", "whatsapp"): {
        "body": "Hi {{first_name}}, your order #{{order_id}} for {{order_item}} "
        "({{order_total}}) is confirmed. Thank you!",
    },
}
