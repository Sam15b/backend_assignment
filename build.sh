#!/usr/bin/env bash
# Render build step: install, collect static, migrate, seed, ensure admin exists.
set -o errexit
set -o pipefail

pip install --upgrade pip
pip install -r requirements.txt

python manage.py collectstatic --no-input
python manage.py migrate --no-input

# Default triggers (+ starter templates the first time). Idempotent; keeps admin edits.
python manage.py seed_notifications

# Create the demo admin from DJANGO_SUPERUSER_EMAIL / DJANGO_SUPERUSER_PASSWORD.
if [[ -n "${DJANGO_SUPERUSER_EMAIL:-}" && -n "${DJANGO_SUPERUSER_PASSWORD:-}" ]]; then
  python manage.py createsuperuser --no-input 2>/dev/null \
    && echo "Admin user created." \
    || echo "Admin user already exists - skipping."
fi
