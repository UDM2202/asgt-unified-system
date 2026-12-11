"""Create demo data: 3 people, labels, projects across SDH / PREP J / Internal, and tasks.

    python manage.py seed_demo            # refuses if projects already exist
    python manage.py seed_demo --reset    # wipes tasks/projects/labels/demo users first

Everything goes through the task services, so the event log and audit log fill up too.
"""

import datetime
import random

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import Role, User
from apps.automations.models import AutomationRule, AutomationRun, Trigger
from apps.core.models import AuditLog, Notification
from apps.events.models import Event
from apps.products.models import Product
from apps.tasks import services
from apps.tasks.models import Label, Project, Task

DEMO_DOMAIN = "demo.asgt.local"
PEOPLE = [
    ("admin", "Amara Okafor", Role.ADMIN, []),
    ("manager", "Tunde Bello", Role.MANAGER, []),
    ("staff", "Chioma Eze", Role.STAFF, ["sdh", "internal"]),
]
LABELS = [
    ("bug", "#c8372d"),
    ("feature", "#1f63d6"),
    ("design", "#8a4fbf"),
    ("content", "#1a7f52"),
    ("infra", "#5b6875"),
]
# Finished work from the past few months, so the dashboard and weekly report have a history to show.
HISTORY = {
    "LCE": ["Punching shear check", "Load combination table", "Rebar schedule export", "Unit tests for slab module",
            "Span/depth ratio warning", "Fix rounding in moment output"],
    "ONB": ["Welcome email copy", "Sample project for new firms", "Invite teammates step", "Track onboarding drop-off"],
    "QB": ["Physics 2019 explanations", "Biology 2020 answer review", "English comprehension set B",
           "Chemistry 2018 diagrams", "Maths 2022 worked solutions", "Government 2021 typo fixes", "Economics 2020 graphs"],
    "MOB": ["Cache last 3 tests offline", "Crash on Android 10 resume", "Faster question loading", "Dark mode polish",
            "Push notification opt-in"],
    "HUB": ["Import tasks from the spreadsheet", "Agree status names", "Set up GitHub webhook", "Write team guide"],
}

PROJECTS = [
    ("sdh", "LCE", "Load calculation engine", "Beam, column and slab calculations to BS EN 1992.", "manager"),
    ("sdh", "ONB", "Customer onboarding", "First-run experience for new engineering firms.", "admin"),
    ("prep-j", "QB", "Question bank 2027", "New past questions and explanations for the 2027 UTME.", "manager"),
    ("prep-j", "MOB", "Mobile app 3.2", "Offline mode and faster practice tests.", "manager"),
    ("internal", "HUB", "Hub rollout", "Move the team's planning into ASGT Hub.", "admin"),
]
# (project, title, status, priority, assignee, due offset days or None, labels, estimate)
TASKS = [
    ("LCE", "Add deflection checks for continuous beams", "in_progress", "high", "staff", 3, ["feature"], 8),
    ("LCE", "Column interaction diagram renders upside down on Safari", "todo", "urgent", "staff", -2, ["bug"], 3),
    ("LCE", "Validate slab thickness against span/depth ratios", "in_review", "medium", "manager", 1, ["feature"], 5),
    ("LCE", "Write unit tests for shear reinforcement module", "todo", "medium", "staff", 6, [], 4),
    ("LCE", "Export calculation sheets to PDF with title block", "backlog", "medium", None, None, ["feature", "design"], 12),
    ("LCE", "Upgrade numeric solver dependency", "done", "low", "manager", -5, ["infra"], 2),
    ("ONB", "Design welcome checklist for new firms", "in_progress", "medium", "admin", 4, ["design"], 6),
    ("ONB", "Sample project with a two-storey frame", "todo", "medium", "staff", 9, ["content"], 5),
    ("ONB", "Fix invite emails landing in spam", "in_review", "high", "admin", 0, ["bug", "infra"], 2),
    ("ONB", "Short video: running your first calculation", "backlog", "low", None, None, ["content"], None),
    ("QB", "Import 2019–2024 Use of English questions", "in_progress", "high", "manager", 2, ["content"], 10),
    ("QB", "Explanations for Physics: waves and optics", "todo", "medium", "manager", 12, ["content"], 8),
    ("QB", "Flag duplicate questions across years", "todo", "low", None, 20, ["feature"], 4),
    ("QB", "Typo report: Chemistry 2021 Q14 answer key", "done", "high", "manager", -3, ["bug"], 1),
    ("MOB", "Offline practice tests", "in_progress", "urgent", "manager", 5, ["feature"], 16),
    ("MOB", "Crash when resuming a timed test on Android 9", "todo", "urgent", "manager", -1, ["bug"], 3),
    ("MOB", "New score summary screen", "in_review", "medium", "manager", 2, ["design"], 6),
    ("MOB", "Release notes for 3.2", "backlog", "low", None, 14, ["content"], 1),
    ("HUB", "Import open tasks from the spreadsheet", "in_progress", "medium", "staff", 1, [], 3),
    ("HUB", "Agree label names with the team", "done", "low", "admin", -6, [], 1),
    ("HUB", "Set up backups for the VPS", "todo", "high", "admin", 7, ["infra"], 4),
]
SUBTASKS = {
    "Offline practice tests": [
        ("Cache question packs on device", "done", "manager"),
        ("Sync answers when back online", "in_progress", "manager"),
        ("Storage limit warning", "todo", None),
    ],
    "Add deflection checks for continuous beams": [
        ("Span/effective depth method", "done", "staff"),
        ("Long-term creep factor", "todo", "staff"),
    ],
}
COMMENTS = {
    "Column interaction diagram renders upside down on Safari": [
        ("staff", "Reproduced on Safari 17. The SVG y-axis isn't flipped before plotting."),
        ("manager", "@chioma can we get this out with the next patch? Two firms have reported it."),
    ],
    "Fix invite emails landing in spam": [
        ("admin", "SPF and DKIM are set now. Waiting on DMARC to propagate."),
    ],
    "Offline practice tests": [
        ("manager", "Packs are about 4 MB each. We should let people choose which subjects to download."),
    ],
}


class Command(BaseCommand):
    help = "Fill the database with demo people, projects and tasks."

    def add_arguments(self, parser):
        parser.add_argument("--reset", action="store_true", help="Delete existing projects, tasks and demo users first.")
        parser.add_argument("--password", default="hub-demo-2026", help="Password for the demo accounts.")

    def handle(self, *args, reset=False, password=None, **opts):
        if not settings.DEBUG and not getattr(settings, "ALLOW_DEMO_SEED", False):
            raise CommandError("seed_demo only runs with DEBUG on. It would put demo data in a real database.")
        if Project.objects.exists() and not reset:
            raise CommandError("Projects already exist. Run with --reset to replace them with demo data.")

        random.seed(7)
        with transaction.atomic():
            if reset:
                self._reset()
            people = self._people(password)
            labels = {name: Label.objects.get_or_create(name=name, defaults={"color": c})[0] for name, c in LABELS}
            projects = self._projects(people)
            self._rules(people)
            self._tasks(people, labels, projects)
            self._history(people, projects)

        self.stdout.write(self.style.SUCCESS("Demo data ready. Log in with any of these:"))
        for key, name, role, _ in PEOPLE:
            self.stdout.write(f"  {key + '@' + DEMO_DOMAIN:<28} {role.label:<8} password: {password}")

    def _history(self, people, projects):
        """Spread work over the last 12 weeks. Bulk updates on purpose: these timestamps can't be set via services."""
        now = timezone.now()
        current = list(Task.objects.values_list("pk", "status"))
        assignees = [people["staff"], people["manager"], people["admin"], people["staff"]]
        for key, titles in HISTORY.items():
            for title in titles:
                task = services.create_task(
                    people["manager"], project=projects[key], title=title, status=Task.Status.DONE,
                    priority=random.choice(["low", "medium", "medium", "high"]), assignee=random.choice(assignees),
                )
                # Skewed towards recent weeks, the way a team picking up a new tool looks.
                done_ago = datetime.timedelta(days=int(84 * random.random() ** 1.6), hours=random.randint(0, 9))
                took = datetime.timedelta(days=random.choice([0, 1, 1, 2, 3, 4, 6, 9, 14]), hours=random.randint(2, 20))
                Task.objects.filter(pk=task.pk).update(created_at=now - done_ago - took, completed_at=now - done_ago)

        # The current tasks were opened over the last six weeks.
        for pk, status in current:
            created = now - datetime.timedelta(days=random.randint(3, 45), hours=random.randint(0, 9))
            fields = {"created_at": created}
            if status == Task.Status.DONE:
                fields["completed_at"] = created + (now - created) * random.uniform(0.3, 0.95)
            Task.objects.filter(pk=pk).update(**fields)

    def _reset(self):
        AutomationRun.objects.all().delete()
        AutomationRule.objects.all().delete()
        Task.objects.all().delete()
        Project.objects.all().delete()
        Label.objects.all().delete()
        Notification.objects.all().delete()
        Event.objects.all()._raw_delete(Event.objects.db)  # events are append-only; bypass for a reset
        AuditLog.objects.all().delete()
        User.objects.filter(email__endswith=f"@{DEMO_DOMAIN}").delete()

    def _rules(self, people):
        """Example rules. They run while the demo tasks are created, so run history has entries."""
        AutomationRule.objects.create(
            name="Hand reviews to Tunde",
            trigger_type=Trigger.TASK_STATUS_CHANGED,
            conditions=[{"field": "to_status", "op": "equals", "value": "in_review"},
                        {"field": "task.product", "op": "equals", "value": "sdh"}],
            actions=[{"type": "assign_user", "params": {"assignee": people["manager"].handle}}],
            created_by=people["admin"],
        )
        AutomationRule.objects.create(
            name="Email the assignee when a task is overdue",
            trigger_type=Trigger.TASK_OVERDUE,
            actions=[{"type": "send_email", "params": {
                "to": "assignee",
                "subject": "{{ task.key }} is {{ days_overdue }} day{{ days_overdue|pluralize }} overdue",
                "body": "{{ task.title }} was due on {{ task.due_date }}.\n\n{{ task.url }}",
            }}],
            created_by=people["admin"],
        )
        AutomationRule.objects.create(
            name="Urgent tasks to Slack",
            trigger_type=Trigger.TASK_CREATED,
            conditions=[{"field": "task.priority", "op": "equals", "value": "urgent"}],
            actions=[{"type": "send_slack", "params": {"channel": "#dev", "message": "Urgent: {{ task.key }} {{ task.title }}\n{{ task.url }}"}}],
            is_active=False,
            description="Turn on once Slack is connected under Integrations.",
            created_by=people["admin"],
        )

    def _people(self, password):
        people = {}
        for key, name, role, products in PEOPLE:
            user = User.objects.create_user(
                f"{key}@{DEMO_DOMAIN}", password, full_name=name, role=role, approved_at=timezone.now()
            )
            user.handle = name.split()[0].lower()
            user.save(update_fields=["handle"])
            if products:
                user.products.set(Product.objects.filter(slug__in=products))
            people[key] = user
        # One pending sign-up so the approval flow has something to show.
        User.objects.create_user(
            f"newhire@{DEMO_DOMAIN}", password, full_name="Ifeoma Nwosu", role=Role.STAFF, is_active=False
        )
        return people

    def _projects(self, people):
        today = timezone.localdate()
        projects = {}
        for slug, key, name, desc, owner in PROJECTS:
            projects[key] = Project.objects.create(
                product=Product.objects.get(slug=slug),
                key=key,
                name=name,
                description=desc,
                owner=people[owner],
                start_date=today - datetime.timedelta(days=random.randint(20, 60)),
                end_date=today + datetime.timedelta(days=random.randint(20, 90)),
            )
        return projects

    def _tasks(self, people, labels, projects):
        today = timezone.localdate()
        reporters = [people["admin"], people["manager"]]
        for key, title, status, priority, assignee, due, task_labels, estimate in TASKS:
            task = services.create_task(
                random.choice(reporters),
                project=projects[key],
                title=title,
                description="",
                status=status,
                priority=priority,
                assignee=people.get(assignee),
                due_date=today + datetime.timedelta(days=due) if due is not None else None,
                estimate_hours=estimate,
                labels=[labels[l] for l in task_labels],
            )
            for sub_title, sub_status, sub_assignee in SUBTASKS.get(title, []):
                services.create_task(
                    task.reporter,
                    project=task.project,
                    parent=task,
                    title=sub_title,
                    status=sub_status,
                    priority=task.priority,
                    assignee=people.get(sub_assignee),
                )
            for author, body in COMMENTS.get(title, []):
                services.add_comment(people[author], task, body)
