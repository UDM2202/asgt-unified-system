# CLAUDE.md

ASGT Hub: an internal ops tool (tasks, automation, reporting) for ASGT's products SDH (Sphere Design Hub) and PREP J.
Phase 1 (foundation and tasks) is built. Phase 2 is automations and integrations; Phase 3 is the dashboard and reporting.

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
- `apps/events`: append-only `Event` plus `services.emit()`, which sends the `event_recorded` signal (the hook
  for Phase 2 automations).
- `apps/tasks`: `Project`, `Task`, `Label`, `Comment`, `Attachment`. `services.py` performs every write,
  `permissions.py` decides access, `queries.py` handles filtering and the activity timeline.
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
- Secrets live only in `.env`. Phase 2 integration tokens must be encrypted at rest.

## UI rules (the user cares a lot about this)

The "drawing office" direction: cool drafting-film greys, slate ink, and ASGT brand blue (`--mark`, from
`brand/asgt-logo.png`) as the single accent, used sparingly for selection, focus and the active state. Primary
buttons stay ink. Status colours avoid blue so they never read as the brand accent. The signature element is the **title block** (`.titleblock`),
used for project headers, the task properties panel and summaries. Font: IBM Plex Sans, with Plex Mono only for
identifiers. Use sentence case. No all-caps eyebrow labels, no gradients, no emoji, and no "→" in buttons.
Button labels say exactly what they do. Use semantic colour tokens (`bg-surface`, `text-ink-muted`, ...) so
light and dark modes both work. Don't hardcode colours. The logo lives in `/brand`.
