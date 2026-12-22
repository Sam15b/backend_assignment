#!/usr/bin/env bash
# Render build step: install, collect static, migrate, seed, ensure admin exists.
set -o errexit
set -o pipefail

pip install --upgrade pip
pip install -r requirements.txt

python manage.py collectstatic --no-input
python manage.py migrate --no-input

# Seed default triggers once the notifications app provides the command (BE-04).
if python manage.py help seed_notifications >/dev/null 2>&1; then
  python manage.py seed_notifications
fi

# Create the demo admin from DJANGO_SUPERUSER_EMAIL / DJANGO_SUPERUSER_PASSWORD.
if [[ -n "${DJANGO_SUPERUSER_EMAIL:-}" && -n "${DJANGO_SUPERUSER_PASSWORD:-}" ]]; then
  python manage.py createsuperuser --no-input 2>/dev/null \
    && echo "Admin user created." \
    || echo "Admin user already exists - skipping."
fi
