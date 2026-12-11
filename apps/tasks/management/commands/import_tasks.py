"""Import tasks from a CSV file, for example the spreadsheet the team used before the hub.

    python manage.py import_tasks tasks.csv --project LCE --dry-run
    python manage.py import_tasks tasks.csv --project LCE --as tunde@asgt.example
    docker compose -f docker-compose.prod.yml exec -T web python manage.py import_tasks - --project LCE < tasks.csv

Columns are matched by header, ignoring case. Only a title is required:
    Title (or Task)       required
    Project               project key or name; ignored when --project is given
    Description (Notes)   free text
    Status                Backlog, To do, In progress, In review, Done (also "open", "doing", "complete")
    Priority              Low, Medium, High, Urgent
    Assignee (Owner)      email, @handle or full name of someone who can see the project
    Due date (Due)        2026-12-31, 31/12/2026 or 31 Dec 2026 (day first)
    Estimate (hours)      a number
    Labels                comma-separated; missing labels are created
    External link         a URL, such as a GitHub issue
    Created, Completed    dates, kept so the dashboard history stays true. Without a Completed date, Done tasks
                          count as completed on the day of the import.
The hub's own CSV export uses the same headers, so an export can be imported into another project.
Other columns (Key, Link, ...) are ignored.

Every row is checked before anything is written. If any row has a problem, nothing is imported.
Nobody is notified and automations don't run, unless you pass --notify.
"""

import csv
import datetime
import decimal
import io
import sys

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.accounts.models import Role, User
from apps.core.bulk import importing
from apps.tasks import services
from apps.tasks.forms import assignable_users
from apps.tasks.models import Label, Project, Task

COLUMNS = {
    "title": ["title", "task", "task title", "name", "summary"],
    "project": ["project", "project key"],
    "description": ["description", "notes", "details"],
    "status": ["status", "state"],
    "priority": ["priority"],
    "assignee": ["assignee", "owner", "assigned to"],
    "due_date": ["due date", "due", "deadline"],
    "estimate_hours": ["estimate (hours)", "estimate", "hours"],
    "labels": ["labels", "label", "tags"],
    "external_ref": ["external link", "github", "issue"],
    "created_at": ["created", "created at", "date created"],
    "completed_at": ["completed", "completed at", "date completed", "done on"],
}

STATUS_ALIASES = {
    "open": Task.Status.TODO, "new": Task.Status.TODO, "not started": Task.Status.TODO, "todo": Task.Status.TODO,
    "doing": Task.Status.IN_PROGRESS, "started": Task.Status.IN_PROGRESS, "wip": Task.Status.IN_PROGRESS,
    "review": Task.Status.IN_REVIEW, "complete": Task.Status.DONE, "completed": Task.Status.DONE,
    "closed": Task.Status.DONE, "finished": Task.Status.DONE,
}
DATE_FORMATS = ["%Y-%m-%d %H:%M", "%Y-%m-%d", "%d/%m/%Y", "%d/%m/%y", "%d-%m-%Y", "%d %b %Y", "%d %B %Y", "%d.%m.%Y"]


def _choice(value, choices, aliases=None):
    v = value.strip().lower()
    for key, label in choices:
        if v in (key, label.lower()):
            return key
    if aliases and v in aliases:
        return aliases[v]
    return None


def _datetime(value):
    """A date or date-and-time from the file, as an aware datetime in local time. Never in the future."""
    for fmt in DATE_FORMATS:
        try:
            parsed = datetime.datetime.strptime(value.strip(), fmt)
        except ValueError:
            continue
        return min(timezone.make_aware(parsed), timezone.now())
    return None


def _date(value):
    for fmt in DATE_FORMATS:
        try:
            return datetime.datetime.strptime(value.strip(), fmt).date()
        except ValueError:
            continue
    return None


class Command(BaseCommand):
    help = "Import tasks from a CSV file. Run with --dry-run first."

    def add_arguments(self, parser):
        parser.add_argument("file", help="CSV file, or - to read from standard input")
        parser.add_argument("--project", help="Project key for rows without a Project column")
        parser.add_argument("--as", dest="actor", help="Email of the person recorded as reporter (default: an admin)")
        parser.add_argument("--dry-run", action="store_true", help="Check every row and report, without saving")
        parser.add_argument("--notify", action="store_true", help="Notify assignees and run automations as usual")

    def handle(self, *args, file, project=None, actor=None, dry_run=False, notify=False, **opts):
        actor = self._actor(actor)
        default_project = self._project(project) if project else None
        rows = self._read(file)
        if not rows:
            raise CommandError("The file has no rows.")

        headers = {h.strip().lower(): h for h in rows[0].keys() if h}
        mapping = {field: next((headers[a] for a in aliases if a in headers), None) for field, aliases in COLUMNS.items()}
        if not mapping["title"]:
            raise CommandError(f"No title column. Found: {', '.join(headers.values())}")
        if not mapping["project"] and not default_project:
            raise CommandError("The file has no Project column, so pass --project KEY.")

        planned, errors = [], []
        for number, row in enumerate(rows, start=2):  # row 1 is the header
            fields, problems = self._parse(row, mapping, default_project)
            if fields is None:
                continue  # blank line
            if problems:
                errors.extend(f"Row {number}: {p}" for p in problems)
            else:
                planned.append(fields)

        if errors:
            for e in errors:
                self.stderr.write(e)
            raise CommandError(f"{len(errors)} problem(s) found. Nothing was imported.")

        summary = {}
        for f in planned:
            summary[f["project"].key] = summary.get(f["project"].key, 0) + 1
        breakdown = ", ".join(f"{n} into {key}" for key, n in summary.items())
        if dry_run:
            self.stdout.write(self.style.SUCCESS(f"Dry run: {len(planned)} task(s) are ready to import ({breakdown})."))
            self.stdout.write(f"New labels that would be created: {', '.join(self._new_labels(planned)) or 'none'}.")
            undated = sum(1 for f in planned if f.get("status") == Task.Status.DONE and "completed_at" not in f)
            if undated:
                self.stdout.write(
                    f"{undated} Done task(s) have no Completed date, so they'll count as completed today. "
                    "Add a Completed column to keep the dashboard history accurate."
                )
            return

        with transaction.atomic():
            labels = {}
            for name in {n for f in planned for n in f["labels"]}:
                labels[name.lower()] = Label.objects.filter(name__iexact=name).first() or Label.objects.create(name=name)
            if notify:
                created = self._create(actor, planned, labels)
            else:
                with importing():
                    created = self._create(actor, planned, labels)
        self.stdout.write(self.style.SUCCESS(f"Imported {len(created)} task(s) ({breakdown}): {created[0]} to {created[-1]}."))

    # ----------------------------------------------------------------- helpers

    def _create(self, actor, planned, labels):
        keys = []
        for f in planned:
            names = f.pop("labels")
            dates = {k: f.pop(k) for k in ("created_at", "completed_at") if k in f}
            task = services.create_task(actor, labels=[labels[n.lower()] for n in names], **f)
            if "completed_at" in dates:
                dates.setdefault("created_at", dates["completed_at"])
            if dates:
                # Timestamps from the old system. Services always stamp "now", so set these afterwards.
                Task.objects.filter(pk=task.pk).update(**dates)
            keys.append(task.key)
        return keys

    def _new_labels(self, planned):
        names = sorted({n for f in planned for n in f["labels"]}, key=str.lower)
        return [n for n in names if not Label.objects.filter(name__iexact=n).exists()]

    def _actor(self, email):
        if email:
            user = User.objects.filter(email__iexact=email, is_active=True).first()
            if not user:
                raise CommandError(f"No active user with the email {email}.")
            return user
        user = User.objects.filter(is_active=True, role=Role.ADMIN).order_by("date_joined").first()
        if not user:
            raise CommandError("There's no active admin yet. Create one, or pass --as EMAIL.")
        return user

    def _project(self, value):
        value = value.strip()
        project = Project.objects.filter(Q(key__iexact=value) | Q(name__iexact=value)).first()
        if not project:
            raise CommandError(f"No project called {value}. Create it in the hub first.")
        return project

    def _read(self, file):
        try:
            if file == "-":
                text = sys.stdin.buffer.read().decode("utf-8-sig")
            else:
                with open(file, encoding="utf-8-sig") as fh:
                    text = fh.read()
        except FileNotFoundError:
            raise CommandError(f"No such file: {file}")
        except UnicodeDecodeError:
            raise CommandError("The file isn't UTF-8. In Excel, use Save As, then 'CSV UTF-8'.")
        return list(csv.DictReader(io.StringIO(text)))

    def _parse(self, row, mapping, default_project):
        get = lambda field: (row.get(mapping[field]) or "").strip() if mapping[field] else ""  # noqa: E731
        if not any((v or "").strip() for v in row.values() if isinstance(v, str)):
            return None, []
        problems = []
        title = get("title")
        if not title:
            problems.append("the title is empty")
        elif len(title) > 200:
            problems.append("the title is longer than 200 characters")

        project = default_project
        if get("project") and not default_project:
            try:
                project = self._project(get("project"))
            except CommandError as e:
                problems.append(str(e))
        if project and project.status == Project.Status.ARCHIVED:
            problems.append(f"{project.key} is archived")

        fields = {"project": project, "title": title, "description": get("description"), "labels": []}

        if get("status"):
            status = _choice(get("status"), Task.Status.choices, STATUS_ALIASES)
            if status:
                fields["status"] = status
            else:
                problems.append(f"unknown status '{get('status')}'")
        if get("priority"):
            priority = _choice(get("priority"), Task.Priority.choices)
            if priority:
                fields["priority"] = priority
            else:
                problems.append(f"unknown priority '{get('priority')}'")
        if get("due_date"):
            due = _date(get("due_date"))
            if due:
                fields["due_date"] = due
            else:
                problems.append(f"can't read the due date '{get('due_date')}' (use 2026-12-31 or 31/12/2026)")
        if get("estimate_hours"):
            try:
                hours = decimal.Decimal(get("estimate_hours").lower().removesuffix("h").strip())
                if hours < 0 or hours >= 10000:
                    raise decimal.InvalidOperation
                fields["estimate_hours"] = hours.quantize(decimal.Decimal("0.1"))
            except decimal.InvalidOperation:
                problems.append(f"the estimate '{get('estimate_hours')}' isn't a number of hours")
        if get("assignee") and project:
            who = get("assignee").lstrip("@")
            people = assignable_users(project).filter(
                Q(email__iexact=who) | Q(handle__iexact=who) | Q(full_name__iexact=who)
            )
            if people.count() == 1:
                fields["assignee"] = people.get()
            elif people.count() > 1:
                problems.append(f"'{who}' matches more than one person; use their email")
            else:
                problems.append(f"'{who}' isn't an active user who can see {project.key}")
        if get("labels"):
            fields["labels"] = [n.strip()[:40] for n in get("labels").split(",") if n.strip()]
        if get("external_ref"):
            fields["external_ref"] = get("external_ref")[:255]
        for field in ("created_at", "completed_at"):
            if get(field):
                when = _datetime(get(field))
                if when:
                    fields[field] = when
                else:
                    problems.append(f"can't read the {field.split('_')[0]} date '{get(field)}'")
        if fields.get("completed_at") and fields.get("status") != Task.Status.DONE:
            fields.pop("completed_at")  # only Done tasks have a completion time
        if fields.get("created_at") and fields.get("completed_at") and fields["created_at"] > fields["completed_at"]:
            problems.append("the Created date is after the Completed date")
        return fields, problems
