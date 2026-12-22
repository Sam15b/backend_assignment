# StarClinch Notification System — Backend

Django + Django REST Framework API for the StarClinch notification assignment. It stores the
triggers, templates, on/off switches and variable mappings, and sends notifications through
**WhatsApp Cloud API (sandbox)**, **Postmark** and **OneSignal Web Push**.

> Status: **basic setup** (BE-02 done). Feature workflows are in progress; the plan lives in
> `docs/backend/` of the assignment workspace.

| | |
|---|---|
| Stack | Python 3.13, Django 5.2 LTS, DRF, SimpleJWT, PostgreSQL (Neon) |
| Hosting | Render (free web service) |
| CI/CD | GitHub Actions → tests on Postgres → Render deploy hook → health check |

## Local setup

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env          # fill in values; leave DATABASE_URL empty for SQLite
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

Check that it works: <http://localhost:8000/api/health/> should return `{"status":"ok","db":"ok","version":"dev"}`.

## Quality checks (the same ones CI runs)

```bash
ruff check . && ruff format --check .
python manage.py makemigrations --check --dry-run
pytest --cov=apps
```

## Project layout

```
config/settings/   base.py · dev.py · test.py · prod.py
apps/core/         health check, error format, permissions (IsAdmin, HasCronSecret)
apps/accounts/     email-login User model (phone for WhatsApp, id = OneSignal external_id)
apps/notifications/ triggers, templates, channels, dispatcher   (in progress)
apps/shop/         demo "order placed" trigger                 (in progress)
tests/             pytest suite
```

All API errors share one format: `{"detail": "...", "code": "...", "errors": {"field": ["..."]}}`.

## Environment variables

See `.env.example` for the full list. Required in production:

| Variable | Purpose |
|----------|---------|
| `DJANGO_SETTINGS_MODULE` | `config.settings.prod` on Render |
| `SECRET_KEY` | Django secret (Render generates it) |
| `DATABASE_URL` | Neon Postgres URL with `?sslmode=require` |
| `FRONTEND_URL`, `CORS_ALLOWED_ORIGINS`, `CSRF_TRUSTED_ORIGINS` | Vercel URL of the frontend |
| `WHATSAPP_ACCESS_TOKEN`, `PHONE_NUMBER_ID`, `WHATSAPP_BUSINESS_ACCOUNT_ID`, `WHATSAPP_API_VERSION` | Meta WhatsApp Cloud API sandbox |
| `EMAIL_PROVIDER`, `POSTMARKAPP_TOKEN`, `POSTMARK_FROM_EMAIL` | Postmark (email provider used) |
| `ONESIGNAL_APP_ID`, `ONESIGNAL_REST_API_KEY` | OneSignal Web Push |
| `CRON_SECRET` | Protects the inactivity cron endpoint |
| `DJANGO_SUPERUSER_EMAIL`, `DJANGO_SUPERUSER_PASSWORD` | Demo admin created on deploy |

## Deployment (Render) and CI/CD

The pipeline is in `.github/workflows/ci-cd.yml`:

1. **On every push and PR:** Ruff lint and format, a missing-migrations check,
   `check --deploy` against the production settings, and pytest against a Postgres 17 service.
2. **On push to `main`, once the tests pass:** it calls the Render **deploy hook**, then polls
   `/api/health/` until the `version` field matches the pushed commit and the DB reports `ok`.

One-time setup:

1. Render → **New → Blueprint**, select this repo (uses `render.yaml`), and fill in the `sync: false` env vars.
   Auto-deploy is off, because GitHub Actions deploys only after the tests pass.
2. Render service → **Settings → Deploy Hook** → copy the URL.
3. GitHub repo → **Settings → Secrets and variables → Actions**:
   - Secret `RENDER_DEPLOY_HOOK_URL` = the deploy hook URL
   - Variable `BACKEND_URL` = `https://<service>.onrender.com`
4. Push to `main`; the **Backend CI/CD** workflow deploys and verifies.

On every deploy, `build.sh` installs dependencies, runs `collectstatic` and the migrations, seeds the triggers, and creates the admin user.

Free-tier note: the Render free instance sleeps after about 15 minutes idle, so the first request can take 30–60 s.
