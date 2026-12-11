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

Everything runs from `docker-compose.prod.yml`: the app, Celery worker and beat, Postgres, Redis, Caddy (free
HTTPS from Let's Encrypt) and a nightly backup service. A 2 GB VPS is enough for the team.

### First time

1. Point a DNS A record for your domain (for example `hub.asgt.example`) at the server. Open ports 80 and 443.
2. Install Docker and Git, then clone the repo:
   `git clone https://github.com/UDM2202/asgt-unified-system.git && cd asgt-unified-system`
3. `cp .env.example .env` and fill it in:
   - `DEBUG=false`, `DOMAIN`, `ALLOWED_HOSTS=<domain>`, `CSRF_TRUSTED_ORIGINS=https://<domain>`,
     `SITE_URL=https://<domain>`
   - `SECRET_KEY`: `python3 -c "import secrets; print(secrets.token_urlsafe(50))"`
   - `FIELD_ENCRYPTION_KEY`: the command in `.env.example`. Keep a copy somewhere safe, outside the server.
   - A strong `POSTGRES_PASSWORD`, and the same password in `DATABASE_URL`.
   - Email: `EMAIL_URL` for a real SMTP service and `DEFAULT_FROM_EMAIL`. Free options: Brevo (300 emails a
     day) or a Gmail account with an app password (`EMAIL_URL=submission://you%40gmail.com:app-password@smtp.gmail.com:587`).
   - `ERROR_EMAILS`: who hears about crashes, failed background jobs and stopped backups.
4. `docker compose -f docker-compose.prod.yml up -d --build`
5. Create the first admin: `docker compose -f docker-compose.prod.yml exec web python manage.py createsuperuser`
6. Check email works: `docker compose -f docker-compose.prod.yml exec web python manage.py sendtestemail you@example.com`
   and `... sendtestemail --admins` for the error address.
7. Take a first backup: `docker compose -f docker-compose.prod.yml exec backup /deploy/backup.sh now`

### Updating

On the server, from the repository folder: `deploy/deploy.sh`. It pulls `main`, rebuilds, runs Django's
production checks and restarts everything. Migrations run when the web container starts.

The compiled CSS (`static/dist/app.css`) is committed, so the server doesn't need Node. Run `npm run css:build`
and commit the result whenever you change templates or `assets/app.css`.

### Backups

The `backup` service writes `backups/db-<date>.dump` (the database) and `backups/media-<date>.tar.gz` (uploaded
files) every night at `BACKUP_HOUR` (02:00 Lagos time by default) and keeps `BACKUP_KEEP_DAYS` (14) days.
A daily check emails `ERROR_EMAILS` if no backup has been written for 36 hours.

These copies are on the same server, so they don't survive losing the server. Copy them somewhere else
regularly, for example with a nightly `rclone copy backups/ gdrive:asgt-hub-backups` (rclone is free and
works with Google Drive).

To restore: `deploy/restore.sh backups/db-<date>.dump [backups/media-<date>.tar.gz]`. It asks you to type
RESTORE, stops the app, replaces the data and starts the app again.

### Safety nets

- A crashed page (500) or a background job that fails after its retries sends an email to `ERROR_EMAILS`.
- Logins lock for 15 minutes after 8 failed attempts on one email, or 24 from one IP address
  (`LOGIN_MAX_FAILURES`, `LOGIN_LOCKOUT_MINUTES`). Resetting the password by email lifts the lock for that account.
- Logs: `docker compose -f docker-compose.prod.yml logs -f web worker beat backup`

## Bring the team in

1. **Products and access.** SDH, PREP J and Internal already exist. Invite people from **Team**, choose their
   role and the products they can see. Staff only see their own products; Managers and Admins see everything.
   People can also request an account from the login page; an Admin or Manager approves them under **Team**.
2. **Projects.** Create each project under **Projects**, with a short key (like `LCE`) that prefixes its task
   numbers. Keys can't be changed later.
3. **Existing tasks.** Export the old spreadsheet as CSV (in Excel: Save As, "CSV UTF-8"). Copy it to the
   server and check it first:

   ```bash
   docker compose -f docker-compose.prod.yml exec -T web python manage.py import_tasks - --project LCE --dry-run < lce.csv
   docker compose -f docker-compose.prod.yml exec -T web python manage.py import_tasks - --project LCE --as you@asgt.example < lce.csv
   ```

   Only a Title column is required. Status, Priority, Assignee (email, @handle or name), Due date (day first:
   31/12/2026), Estimate, Labels, Description, External link, Created and Completed are used when present.
   Every row is checked first, and nothing is imported if any row has a problem; the errors list the row
   numbers. Imports don't notify anyone or run automations unless you add `--notify`. Include Completed dates
   for finished work, or it all counts as completed on import day in the dashboard.
4. **Integrations.** Connect GitHub, Slack and WhatsApp under **Integrations** (see below), then turn on the
   automations you want under **Automations**.
5. **Weekly email.** Ask people to tick "Email me the weekly report" under Account settings if they want it.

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
