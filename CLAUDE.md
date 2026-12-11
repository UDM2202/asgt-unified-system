# CLAUDE.md

ASGT Hub: an internal ops tool (tasks, automation, reporting) for ASGT's products SDH (Sphere Design Hub) and PREP J.
Phase 1 (foundation and tasks), Phase 2 (automations and integrations) and Phase 3 (dashboard and reporting) are built.

## Commands

```bash
docker compose up -d                                  # dev stack on :8000, Mailpit on :8025
docker compose run --rm web pytest                    # run tests (always use Docker; it forces test settings)
docker compose run --rm web python manage.py makemigrations
docker compose exec web python manage.py seed_demo [--reset]
npm run css:build | npm run css:watch                 # Tailwind; output is committed
```

The network on the dev machine is slow. Avoid adding Docker images or big packages without a good reason.

## Layout

- `asgt_hub/settings/{base,dev,prod,test}.py`: all config from env via django-environ.
- `apps/core`: `UUIDModel` base, `AuditLog`, `Notification`, `audit.py` (snapshot/diff/record), `notify.py`,
  `http.py` (htmx response helpers), `templatetags/ui.py` (icons, status/priority glyphs, avatars, `control`
  filter, `mentions` filter; registered as a template builtin), `seed_demo` command.
- `apps/accounts`: custom `User` (email login, `role`, `handle` for @mentions, `products` M2M, `approved_at`).
  `permissions.py` holds the role rules.
- `apps/products`: `Product` (SDH, PREP J, Internal are created by a data migration).
- `apps/events`: append-only `Event` plus `services.emit()`, which sends the `event_recorded` signal.
  `current_automation_run` (a ContextVar) tags events emitted during a run with `via_automation`.
- `apps/integrations`: `IntegrationConfig` (one per provider, Fernet-encrypted `credentials`, via `crypto.py`),
  `WebhookDelivery` (dedupe), `clients.py` (Slack, WhatsApp mock/Cloud, email; raise `TransientError` to retry
  or `PermanentError` to fail), `github.py` (HMAC-verified webhook at `/hooks/github/`).
- `apps/automations`: `AutomationRule` (trigger, conditions JSON, actions JSON) and `AutomationRun` (one per
  rule and event). `engine.py` builds the context and evaluates conditions; `actions.py` declares each action's
  params and runner; `tasks.py` has `dispatch_event`, `execute_run` (per-action results, backoff retries) and
  `check_overdue_tasks` (beat, every 15 min). `signals.py` ignores `via_automation` events to prevent loops.
  The rule builder is `static/js/rules.js`, fed by `_builder_meta()` in views via `json_script`.
- `apps/tasks`: `Project`, `Task`, `Label`, `Comment`, `Attachment`. `services.py` performs every write,
  `permissions.py` decides access, `queries.py` handles filtering and the activity timeline.
- `apps/reports`: read-only. `metrics.py` computes the dashboard and weekly report from `visible_tasks`/`visible_projects`
  (bucketing happens in Python, in local time). Views are `/dashboard/`, `/reports/weekly/` and `/reports/tasks.csv`
  (same filters as All tasks). `tasks.send_weekly_reports` runs Monday 08:00 for users with `weekly_report` on.
  Charts are server-rendered HTML and CSS, with no chart library. A `[data-tip]` element shows its
  `<template data-tip-body>` as a tooltip (`app.js`), and every chart has a "Show as a table" fallback.
- Ops: `deploy/` has `deploy.sh` (update the server), `backup.sh` (run by the prod `backup` service; nightly
  pg_dump plus a media tarball into `./backups`) and `restore.sh`. `core.tasks.check_backups` emails `ADMINS`
  (`ERROR_EMAILS`) when backups go stale, and `asgt_hub/celery.py` emails them when a job fails for good.
  `accounts/throttle.py` locks logins through the Redis cache (database 1). `tasks` has the
  `import_tasks` command (CSV, validates every row first). It wraps writes in `core.bulk.importing()`, which
  keeps services and events but skips notifications and automations.
- `templates/`: `base.html`, `layouts/{app,auth}.html`, `components/`, with one folder per app. Partials start with `_`.
- `assets/app.css`: Tailwind source with the design tokens. `static/js/app.js`: all client JS.
  `static/vendor`: htmx and SortableJS.

## Conventions

- **Writes go through services.** Never save a Task, Project or Comment from a view. Services record the
  AuditLog and emit Events, and automations depend on that.
- **Permissions:** Admin and Manager see everything. Staff see only their products. Staff edit tasks they're
  assigned to or reported, and comment on any task they can see. Managers can only grant the Staff role.
  Out-of-scope objects return 404, and forbidden actions return 403.
- UUID primary keys everywhere. `obj.pk` is set before saving, so use `obj._state.adding` to detect new objects.
- Tasks are addressed by key (`LCE-12`). Numbers are allocated under `select_for_update` on the project.
- htmx: modal forms return 204 with `HX-Refresh` or `HX-Redirect` on success, and re-render on error.
  Toasts go through the `HX-Trigger` "toast" event (`core.http.with_toast`).
- Emails are sent through the Celery task `core.tasks.send_email`, queued with `transaction.on_commit`.
- Attachments are served only through a permission-checked view, never from a public media URL.
- Secrets live only in `.env`. Integration tokens are encrypted at rest and never rendered back or audited.
- Adding an action: declare it in `actions.ACTIONS` with `Param`s and a runner; the builder and validation
  pick it up. Adding a trigger: an `EventType`, a `Trigger` choice and its `engine.FIELDS` entry.
- web, worker and beat share one image (`asgt-hub:dev`); rebuild with `docker compose build web` after
  changing requirements.

## UI rules (the user cares a lot about this)

The "drawing office" direction: cool drafting-film greys, slate ink, and ASGT brand blue (`--mark`, from
`brand/asgt-logo.png`) as the single accent, used sparingly for selection, focus and the active state. Primary
buttons stay ink. Status colours avoid blue so they never read as the brand accent. The signature element is the **title block** (`.titleblock`),
used for project headers, the task properties panel and summaries. Font: IBM Plex Sans, with Plex Mono only for
identifiers. Use sentence case. No all-caps eyebrow labels, no gradients, no emoji, and no "→" in buttons.
Button labels say exactly what they do. Use semantic colour tokens (`bg-surface`, `text-ink-muted`, ...) so
light and dark modes both work. Don't hardcode colours. The logo lives in `/brand`.
