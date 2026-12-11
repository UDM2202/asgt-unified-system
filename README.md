# ASGT Hub

Internal operations system for Advanced System Global Technologies: tasks, projects and (soon) automation and
reporting across **SDH** (Sphere Design Hub) and **PREP J**.

Stack: Python 3.12, Django 5.2, PostgreSQL, Celery + Redis, Django templates + htmx + Tailwind v4, Docker.

## Run it locally

Needs Docker Desktop and Node 18+ (Node is only used to compile the CSS).

```bash
cp .env.example .env            # then set SECRET_KEY (any long random string)
npm install                     # Tailwind CLI, once
npm run css:build               # or `npm run css:watch` while editing templates
docker compose up -d            # web, worker, beat, Postgres, Redis, Mailpit
docker compose exec web python manage.py seed_demo
```

Open http://localhost:8000 and log in with one of the demo accounts (password `hub-demo-2026`):

| Email                       | Role    | Sees                    |
|-----------------------------|---------|-------------------------|
| admin@demo.asgt.local       | Admin   | Everything              |
| manager@demo.asgt.local     | Manager | Everything              |
| staff@demo.asgt.local       | Staff   | SDH and Internal only   |

Emails sent in development (invites, mentions, password resets) land in Mailpit at http://localhost:8025.

Other useful commands:

```bash
docker compose run --rm web pytest                    # tests
docker compose exec web python manage.py createsuperuser
docker compose exec web python manage.py seed_demo --reset
docker compose logs -f web worker
```

The Django admin is at `/django-admin/` (needs a superuser).

## Environment variables

All configuration comes from `.env` (see `.env.example`).

| Variable               | What it does                                                        |
|------------------------|---------------------------------------------------------------------|
| `SECRET_KEY`           | Django secret. Required. Long and random in production.             |
| `DEBUG`                | `true` in development only.                                         |
| `ALLOWED_HOSTS`        | Comma-separated host names the site answers on.                     |
| `CSRF_TRUSTED_ORIGINS` | Full origins, e.g. `https://hub.example.com`.                       |
| `SITE_URL`             | Public base URL, used in email links.                               |
| `DATABASE_URL`         | Postgres URL, e.g. `postgres://user:pass@db:5432/asgt_hub`.         |
| `POSTGRES_*`           | Used by the Postgres container to create the database.             |
| `REDIS_URL`            | Celery broker.                                                      |
| `EMAIL_URL`            | SMTP settings, e.g. `smtp+tls://user:pass@smtp.example.com:587`.    |
| `DEFAULT_FROM_EMAIL`   | Sender for outgoing email.                                          |
| `MAX_UPLOAD_MB`        | Largest file people can attach to a task (default 10).              |
| `DOMAIN`               | Production only: the domain Caddy gets an HTTPS certificate for.    |
| `FIELD_ENCRYPTION_KEY` | Fernet key that encrypts integration tokens. Required. Generate with the command in `.env.example`. Changing it makes saved tokens unreadable; re-enter them. |
| `AUTOMATION_MAX_RETRIES` | How many times a failing automation retries before giving up (default 5). |

## Deploy to a VPS

1. Point a DNS A record for your domain at the server and open ports 80 and 443.
2. Install Docker, clone the repo, `cp .env.example .env` and fill it in with `DEBUG=false`, your `DOMAIN`,
   `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS=https://<domain>`, `SITE_URL=https://<domain>`, strong database
   credentials and real SMTP settings.
3. `docker compose -f docker-compose.prod.yml up -d --build`
4. `docker compose -f docker-compose.prod.yml exec web python manage.py createsuperuser`

Caddy gets and renews the HTTPS certificate automatically. Uploaded files live in the `media` volume and the
database in `pgdata`; back both up.

The compiled CSS (`static/dist/app.css`) is committed, so the server doesn't need Node. Run `npm run css:build`
and commit the result whenever you change templates or `assets/app.css`.

## Automations and integrations

Admins and managers build rules under **Automations**: a trigger, optional conditions, then actions that run in
order. Every run is logged under **Run history**, including runs skipped because a condition didn't match.

- Triggers: task created, task status changed, task overdue (checked every 15 minutes by Celery beat, once per
  task per due date), GitHub issue opened, GitHub pull request merged.
- Actions: create a task, change status, assign someone, post to Slack, send a WhatsApp message, send an email.
  Titles and messages accept values like `{{ task.key }}`; the builder lists the ones available per trigger.
- A merged pull request can change the status of every task whose key (`LCE-12`) appears in its title, body or
  branch.
- Network failures and 5xx/429 responses retry with backoff (30s, 1m, 2m, ... up to 30m). Actions that already
  worked aren't repeated. Configuration errors fail straight away; fix them and press **Retry this run**.
- Changes made by an automation never trigger other automations, so rules can't loop.

Admins connect services under **Integrations**. Tokens are encrypted in the database and never shown again.

- **GitHub:** in the repository go to Settings, Webhooks, Add webhook. Use the payload URL shown on the page,
  content type `application/json`, the same secret you saved in the hub, and the Issues and Pull requests
  events. Requests with a bad signature are rejected, and redeliveries are ignored. Map each `owner/repo` to a
  product so its events land in the right place. For local testing, expose port 8000 with a tunnel.
- **Slack:** either an incoming webhook URL (posts to one channel) or a bot token `xoxb-...` with the
  `chat:write` scope plus a default channel.
- **WhatsApp:** starts in mock mode, which logs messages instead of sending them. For live mode, add the phone
  number ID and a permanent access token from the Meta WhatsApp Cloud API. Free-form text only reaches people
  who messaged the business in the last 24 hours; use an approved template otherwise. People add their
  WhatsApp number on their profile.
- **Email** uses the SMTP settings above. In development, Mailpit at http://localhost:8025 catches everything.

`seed_demo` creates three example rules.

## Dashboard and reports

Everyone has a **Dashboard** and a **Weekly report**. Both count only the products the person can see.

- **Dashboard:** open and overdue work, tasks created and completed over the last 7 days, 4 weeks or 12 weeks,
  median time from creation to completion, open work by status and by person, overdue tasks, and a health
  table for active projects. Filter by product. Every chart can be read as a table, and its values show on
  hover or keyboard focus.
- **Weekly report:** for any Monday-to-Sunday week, what was completed (grouped by project and person) and
  what was created, plus what's overdue now and what's due in the following 7 days.
- **Weekly email:** anyone can turn on "Email me the weekly report" under Account settings. Celery beat sends
  last week's report every Monday at 08:00 Lagos time.
- **CSV export:** the All tasks list and each project's list have a "Download as CSV" link that uses the
  filters currently applied. Cells that a spreadsheet would run as a formula are quoted.

Counts include subtasks. `seed_demo` backdates its tasks over the last 12 weeks so the charts have a history.

## What's in Phase 1

- Email login, self sign-up with admin approval, email invites, password reset
- Roles: Admin, Manager, Staff. Staff only see the products they've been given access to
- Projects per product, with a kanban board (drag and drop) and a filterable list
- Tasks with subtasks, labels, estimates, due dates, external links, comments, @mentions and file attachments
- In-app notifications, plus email for mentions, assignments and sign-ups
- An append-only event log and an audit log written on every change
