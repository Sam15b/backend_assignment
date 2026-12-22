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
