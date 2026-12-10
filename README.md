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

## What's in Phase 1

- Email login, self sign-up with admin approval, email invites, password reset
- Roles: Admin, Manager, Staff. Staff only see the products they've been given access to
- Projects per product, with a kanban board (drag and drop) and a filterable list
- Tasks with subtasks, labels, estimates, due dates, external links, comments, @mentions and file attachments
- In-app notifications, plus email for mentions, assignments and sign-ups
- An append-only event log and an audit log written on every change
