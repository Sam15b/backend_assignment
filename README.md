# StarClinch Notification System — Backend

Django + Django REST Framework API for the StarClinch notification assignment. It stores the
triggers, templates, on/off switches and variable mappings, and sends notifications through
**WhatsApp Cloud API (sandbox)**, **Postmark** (Brevo as a fallback) and **OneSignal Web Push**.

| | |
|---|---|
| Stack | Python 3.13, Django 5.2 LTS, DRF, SimpleJWT, PostgreSQL (Neon) |
| Hosting | Render (free web service) |
| CI/CD | GitHub Actions → tests on Postgres → Render deploy hook → health check |
| Scheduler | GitHub Actions cron → `POST /api/cron/inactivity/` every 15 min |
| Frontend | Next.js on Vercel (`frontend_assignment` repo) |

## Live demo

| | |
|---|---|
| Website + admin panel (Vercel) | https://frontendassignment-tau.vercel.app |
| Backend API (Render) | https://backend-assignment-mkw2.onrender.com/api |
| Health check | https://backend-assignment-mkw2.onrender.com/api/health/ |
| Walkthrough video | _added after recording_ |

The free Render instance sleeps after about 15 minutes idle. Open the health check first and wait
for `"status": "ok"` (30–60 s the first time).

### Log in as admin

1. Open https://frontendassignment-tau.vercel.app/login.
2. Sign in with the demo admin account. Its email and password are shared with the submission;
   they are not committed here. (On deploy, `build.sh` creates this account from
   `DJANGO_SUPERUSER_EMAIL` / `DJANGO_SUPERUSER_PASSWORD`.)
3. Admins land on **Notification Settings** (`/admin/notifications`): rows are triggers, columns are
   WhatsApp, Email and Web Push. **Logs** (`/admin/logs`) shows every send.

To try the user side, register a normal account at `/register`, then click **Enable browser
notifications** on the dashboard. Logging in and out fires the Login and Logout triggers.

**Providers on the live deploy:** WhatsApp Cloud API (Meta sandbox, plain-text mode), Postmark
(email) and OneSignal (Web Push). WhatsApp only reaches numbers on the Meta test recipient list.

## How it works

- A **trigger** is something that happens on the website (login, logout, not logged in for a week…).
  Each trigger is one row of the admin table.
- A **channel** is a way to reach the user: WhatsApp, Email, Web Push (browser). Each channel is a column.
- A **template** is the message for one trigger on one channel (one cell). It has an on/off toggle.

When the website code calls `fire_trigger("login", user, context)`, the dispatcher looks at the three
cells of that row and, for each one, sends the message only if the cell has a template, the toggle is
on, the template is ready (complete; in WhatsApp template mode also approved by Meta), the row is active and the
user has a recipient on that channel. Every outcome — sent, failed or skipped with a reason — is
written to `NotificationLog`. Sending runs on a small thread pool after the database transaction
commits, so a slow provider never slows down login.

## Triggers built

| Key | Fires when | Extra variables |
|-----|------------|-----------------|
| `login` | User signs in (`POST /api/auth/login/`) | – |
| `logout` | User signs out (`POST /api/auth/logout/`, once per refresh token) | – |
| `password_reset` | User asks for a reset link (`POST /api/auth/password-reset/`) | `reset_link` |
| `order_placed` | User books in the shop (`POST /api/shop/orders/`) | `order_id`, `order_item`, `order_total` |
| `inactive_1d` | No visit for 24 h (scheduler, once per absence) | `days_inactive` |
| `inactive_1w` | No visit for 7 days (scheduler, once per absence) | `days_inactive` |

Every trigger also gets `first_name` (falls back to "there"), `last_name`, `email`, `site_name`,
`site_url` and `event_time`. Write them as `{{first_name}}`; unknown variables are rejected when
saving, with a did-you-mean hint.

### Adding a trigger

- **Inactivity** (e.g. "Not logged in for 5 min (demo)"): create it in the admin with a time threshold.
  The scheduler picks it up on its next run. Nothing else to do.
- **Event** (e.g. "Order shipped"): create the row and its templates in the admin, then call
  `fire_trigger("order_shipped", user, {...})` where the event happens in code. Until then, the admin's
  **Fire now** button (`POST /api/admin/triggers/{id}/fire/`) sends it for testing.

## API

All JSON under `/api`. Authenticated calls send `Authorization: Bearer <access>`; admin calls need a staff user.
Every error has the same shape: `{"detail": "...", "code": "...", "errors": {"field": ["..."]}}`.

| Method | Path | Notes |
|--------|------|-------|
| GET | `/health/` | `{"status","db","version"}` |
| POST | `/auth/register/` | → 201 `{user, access, refresh}` |
| POST | `/auth/login/` | → `{user, access, refresh}` · fires `login` |
| POST | `/auth/logout/` | `{refresh}` → 204 · fires `logout` once |
| POST | `/auth/token/refresh/` | rotating refresh tokens |
| GET/PATCH | `/auth/me/` | name + phone (E.164); also marks the user as active |
| POST | `/auth/password-reset/` | always 202 · fires `password_reset` |
| POST | `/auth/password-reset/confirm/` | `{uid, token, new_password}` → 204 |
| POST | `/push/subscription/` | `{subscription_id}` from the OneSignal SDK |
| GET/POST | `/shop/orders/` | POST fires `order_placed` |
| GET | `/admin/notification-matrix/` | the whole admin screen in one call |
| CRUD | `/admin/triggers/` | built-in triggers: key locked, delete → 409 |
| POST | `/admin/triggers/{id}/fire/` | `{user_id?}` manual fire, per-channel results |
| GET | `/admin/variables/` | variables per trigger for the editor |
| POST/GET/PATCH/DELETE | `/admin/templates/` | one per cell, duplicate → 409 `cell_taken` |
| POST | `/admin/templates/{id}/toggle/` | `{is_enabled}` |
| POST | `/admin/templates/{id}/preview/` | `{context?}` → rendered message + missing variables |
| POST | `/admin/templates/{id}/test/` | `{to?, context?}` → send now (ignores the toggle, 10/min) |
| POST | `/admin/templates/{id}/whatsapp/submit/` | register on Meta → PENDING |
| POST | `/admin/templates/{id}/whatsapp/sync/` | pull approval status from Meta |
| GET | `/admin/logs/` | filters: `trigger, channel, status, is_test, user, since` |
| GET | `/admin/logs/summary/` | last 24 h counts per channel |
| POST | `/cron/inactivity/` | header `X-Cron-Secret` → `{"checked","fired"}` |

### WhatsApp send mode (`WHATSAPP_SEND_MODE`)

- **`text` (default):** the body is rendered with its `{{variables}}` and sent as a normal WhatsApp text
  message. There is no Meta template and no approval step; `submit`/`sync` return `409 whatsapp_text_mode`.
  WhatsApp only delivers text messages inside the **24-hour window** after the recipient messaged the
  business number, so each demo phone should send "hi" to the Meta test number first. A closed window
  shows a readable error (Meta code 131047) in Logs and Test send.
- **`template`:** the full Meta template lifecycle below. Set this on Render to switch back; no migration
  is needed.

### WhatsApp template lifecycle (template mode)

`DRAFT → submit → PENDING → sync → APPROVED` (or `REJECTED` with Meta's reason). Templates are
registered as `<trigger>_whatsapp_v<N>`. Editing the text of a submitted template sets it back to
`DRAFT` and the next submit creates `v<N+1>` (the old version is deleted on Meta). Common mistakes are
caught before calling Meta, for example a body that starts or ends with a variable. PENDING templates
are re-synced automatically when the matrix loads (at most once a minute).

## Local setup

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env          # leave DATABASE_URL empty for SQLite, EMAIL_PROVIDER=console
python manage.py migrate
python manage.py seed_notifications            # add --with-templates to fill every cell
python manage.py createsuperuser
python manage.py runserver
```

Check that it works: <http://localhost:8000/api/health/>.

Useful commands: `check_inactivity` (run the scheduler once), `prune_logs --days 30`.

> If your `.env` points `DATABASE_URL` at the shared Neon database, run local migrations and tests
> against SQLite instead, e.g. `DATABASE_URL=sqlite:///db.sqlite3 pytest`.

## Quality checks (the same ones CI runs)

```bash
ruff check . && ruff format --check .
python manage.py makemigrations --check --dry-run
pytest --cov=apps
```

Tests never call real providers: Postmark, Brevo, Meta and OneSignal are mocked with `responses`,
and an autouse guard fails any real HTTP request.

## Environment variables

See `.env.example` for the full list.

| Variable | Purpose |
|----------|---------|
| `DJANGO_SETTINGS_MODULE` | `config.settings.prod` on Render |
| `SECRET_KEY` | Django secret (Render generates it) |
| `DATABASE_URL` | Neon Postgres URL with `?sslmode=require` |
| `FRONTEND_URL`, `CORS_ALLOWED_ORIGINS`, `CSRF_TRUSTED_ORIGINS` | Vercel URL (reset links and push click URLs use `FRONTEND_URL`) |
| `WHATSAPP_ACCESS_TOKEN`, `PHONE_NUMBER_ID`, `WHATSAPP_BUSINESS_ACCOUNT_ID`, `WHATSAPP_API_VERSION` | Meta WhatsApp Cloud API sandbox |
| `WHATSAPP_SEND_MODE` | `text` (default: plain text with variables filled in, no approval) or `template` (Meta templates + approval) |
| `EMAIL_PROVIDER` | `postmark` (default), `brevo` or `console` |
| `POSTMARKAPP_TOKEN`, `POSTMARK_FROM_EMAIL` | Postmark server token + verified sender |
| `BREVO_API_KEY`, `BREVO_FROM_EMAIL` | only if `EMAIL_PROVIDER=brevo` |
| `ONESIGNAL_APP_ID`, `ONESIGNAL_REST_API_KEY` | OneSignal Web Push |
| `CRON_SECRET` | protects `/api/cron/inactivity/` |
| `NOTIFICATION_WORKERS` | sender threads (default 4) |
| `DJANGO_SUPERUSER_EMAIL`, `DJANGO_SUPERUSER_PASSWORD` | demo admin created on deploy |

**Email provider:** Postmark, as named in the brief. While a Postmark account is pending approval it
can only send to addresses on the sender's domain, so test with your own verified address. Switching
to Brevo needs only `EMAIL_PROVIDER=brevo` and its two variables.

## Sandbox notes

- **WhatsApp:** only numbers on the Meta test recipient list receive messages. Set the admin's phone
  number on the Profile page so test sends reach it. In text mode, send "hi" from each phone to the
  business number to open the 24-hour window. The temporary access token expires after about
  24 h: update `WHATSAPP_ACCESS_TOKEN` on Render, or use a System User token.
- **OneSignal:** an app is bound to one origin (the Vercel URL). Use a separate app for `localhost`.
- **Inactivity cron:** `.github/workflows/inactivity-cron.yml` runs every 15 minutes. It needs the
  repo variable `BACKEND_URL` and the secret `CRON_SECRET`. For a demo, run it from the Actions tab,
  use the admin's **Fire now**, or create an inactivity trigger with a 5-minute threshold.

## Security notes

- Tokens are never logged or returned. Provider responses are stored without headers, and recipients are masked in the API.
- Variable values are HTML-escaped in emails. Custom HTML bodies are written by admins and are trusted.
- Password reset never reveals whether an account exists. Links are single-use, expire after 1 hour,
  and revoke the user's other sessions.
- Throttles: anonymous 30/min, users 120/min, login 10/min, password reset 5/min, test sends 10/min.

## Deployment (Render) and CI/CD

The pipeline is in `.github/workflows/ci-cd.yml`:

1. **On every push and PR:** Ruff lint and format, a missing-migrations check,
   `check --deploy` against the production settings, and pytest against a Postgres 17 service.
2. **On push to `main`, once the tests pass:** it calls the Render **deploy hook**, then polls
   `/api/health/` until the `version` field matches the pushed commit and the DB reports `ok`.

On every deploy, `build.sh` installs dependencies, runs `collectstatic` and **the migrations**
(`notifications` 0001–0004, `shop` 0001), seeds the triggers and creates the admin user.

One-time setup:

1. Render → **New → Blueprint**, select this repo (uses `render.yaml`), and fill in the `sync: false` env vars.
2. Render service → **Settings → Deploy Hook** → copy the URL.
3. GitHub repo → **Settings → Secrets and variables → Actions**:
   - Secrets `RENDER_DEPLOY_HOOK_URL`, `CRON_SECRET`
   - Variable `BACKEND_URL` = `https://<service>.onrender.com`
4. Push to `main`.

Free-tier note: the Render free instance sleeps after about 15 minutes idle, so the first request can
take 30–60 s (the 15-minute cron ping keeps it mostly warm). Background threads die on a restart, and
any log stuck in `queued` for more than 10 minutes is marked `failed: worker_lost`.
