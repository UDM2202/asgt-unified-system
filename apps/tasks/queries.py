"""Read-side helpers: filtering task lists and building a task's activity timeline."""

import datetime

from django.db.models import Case, Count, F, IntegerField, Q, Value, When
from django.utils import timezone

from apps.accounts.models import User
from apps.events.models import Event, EventType

from .models import Label, Project, Task

PRIORITY_ORDER = Case(
    *[When(priority=k, then=Value(v)) for k, v in Task.PRIORITY_RANK.items()], output_field=IntegerField()
)


def with_counts(qs):
    return qs.annotate(
        subtask_count=Count("subtasks", distinct=True),
        subtask_done=Count("subtasks", filter=Q(subtasks__status=Task.Status.DONE), distinct=True),
        comment_count=Count("comments", distinct=True),
    ).prefetch_related("labels")


def filter_tasks(qs, data, user):
    """Apply cleaned TaskFilterForm data to a task queryset."""
    today = timezone.localdate()
    if q := data.get("q"):
        q = q.strip()
        cond = Q(title__icontains=q) | Q(description__icontains=q)
        if "-" in q:
            key, _, num = q.upper().rpartition("-")
            if num.isdigit():
                cond |= Q(project__key=key, number=int(num))
        qs = qs.filter(cond)
    if product := data.get("product"):
        qs = qs.filter(project__product__slug=product)
    if project := data.get("project"):
        qs = qs.filter(project__key=project)
    if assignee := data.get("assignee"):
        if assignee == "me":
            qs = qs.filter(assignee=user)
        elif assignee == "none":
            qs = qs.filter(assignee__isnull=True)
        else:
            qs = qs.filter(assignee__handle=assignee)
    if status := data.get("status"):
        qs = qs.exclude(status=Task.Status.DONE) if status == "open" else qs.filter(status=status)
    if priority := data.get("priority"):
        qs = qs.filter(priority=priority)
    if label := data.get("label"):
        qs = qs.filter(labels__name=label)
    due = data.get("due")
    if due == "overdue":
        qs = qs.filter(due_date__lt=today).exclude(status=Task.Status.DONE)
    elif due == "today":
        qs = qs.filter(due_date=today)
    elif due == "week":
        qs = qs.filter(due_date__gte=today, due_date__lte=today + datetime.timedelta(days=7))
    elif due == "none":
        qs = qs.filter(due_date__isnull=True)

    sort = data.get("sort") or "-updated_at"
    if sort == "priority":
        qs = qs.annotate(prank=PRIORITY_ORDER).order_by("prank", "due_date")
    elif sort == "due_date":
        qs = qs.order_by(F("due_date").asc(nulls_last=True), "-updated_at")
    else:
        qs = qs.order_by(sort)
    return qs.distinct()


# --------------------------------------------------------------------------- Activity timeline

_FIELD_NAMES = {
    "title": "title",
    "description": "description",
    "priority": "priority",
    "due_date": "due date",
    "estimate_hours": "estimate",
    "labels": "labels",
    "external_ref": "external link",
    "project": "project",
    "parent": "parent task",
}


def _fmt_date(value):
    if not value:
        return "none"
    d = datetime.date.fromisoformat(value)
    return f"{d.day} {d:%b %Y}"


def _describe_change(field, change, lookups):
    old, new = change.get("from"), change.get("to")
    if field == "priority":
        return f"set priority to {Task.Priority(new).label}"
    if field == "due_date":
        return f"changed the due date to {_fmt_date(new)}" if new else "removed the due date"
    if field == "estimate_hours":
        return f"set the estimate to {new} h" if new else "removed the estimate"
    if field == "labels":
        names = [lookups["labels"].get(i, "a deleted label") for i in new or []]
        return f"set labels to {', '.join(names)}" if names else "removed all labels"
    if field == "title":
        return f"renamed the task from “{old}”"
    if field == "project":
        return "moved the task to another project"
    return f"changed the {_FIELD_NAMES.get(field, field)}"


def activity(task):
    """Comments and events for one task, oldest first, ready for the template."""
    events = list(
        Event.objects.filter(payload__task_id=str(task.pk))
        .exclude(type__in=[EventType.COMMENT_ADDED, EventType.TASK_STATUS_CHANGED, EventType.TASK_ASSIGNED])
        .select_related("actor")
    )
    user_ids = set()
    label_ids = set()
    for e in events:
        for field, change in (e.payload.get("changes") or {}).items():
            if field == "assignee":
                user_ids.update(v for v in (change.get("from"), change.get("to")) if v)
            if field == "labels":
                label_ids.update(change.get("to") or [])
    lookups = {
        "users": {str(u.pk): u.full_name for u in User.objects.filter(pk__in=user_ids)},
        "labels": {str(l.pk): l.name for l in Label.objects.filter(pk__in=label_ids)},
    }

    items = []
    for e in events:
        if e.type == EventType.TASK_CREATED:
            items.append({"kind": "event", "at": e.created_at, "actor": e.actor, "text": "created the task"})
        elif e.type == EventType.ATTACHMENT_ADDED:
            items.append({"kind": "event", "at": e.created_at, "actor": e.actor, "text": f"attached {e.payload.get('name')}"})
        elif e.type == EventType.TASK_UPDATED:
            for field, change in (e.payload.get("changes") or {}).items():
                if field == "status":
                    items.append({
                        "kind": "status", "at": e.created_at, "actor": e.actor, "status": change["to"],
                        "text": f"moved this to {Task.Status(change['to']).label}",
                    })
                elif field == "assignee":
                    to = change.get("to")
                    text = f"assigned this to {lookups['users'].get(to, 'someone')}" if to else "removed the assignee"
                    items.append({"kind": "event", "at": e.created_at, "actor": e.actor, "text": text})
                else:
                    items.append({
                        "kind": "event", "at": e.created_at, "actor": e.actor,
                        "text": _describe_change(field, change, lookups),
                    })
    for c in task.comments.select_related("author"):
        items.append({"kind": "comment", "at": c.created_at, "actor": c.author, "comment": c})
    items.sort(key=lambda i: i["at"])
    return items


def project_progress(projects):
    """Annotate projects with task totals for progress bars."""
    return projects.annotate(
        total=Count("tasks", distinct=True),
        done=Count("tasks", filter=Q(tasks__status=Task.Status.DONE), distinct=True),
        overdue=Count(
            "tasks",
            filter=Q(tasks__due_date__lt=timezone.localdate()) & ~Q(tasks__status=Task.Status.DONE),
            distinct=True,
        ),
    )


def project_for_key(key):
    return Project.objects.select_related("product", "owner").get(key=key.upper())
