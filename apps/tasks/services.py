"""All writes to projects, tasks, comments and attachments go through here.

Each function records an AuditLog row and emits an Event, so views stay thin and the
event stream (used later by automations and reports) is always complete.
"""

import re

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from apps.accounts.models import User
from apps.core import audit
from apps.core.models import Notification
from apps.core.notify import notify
from apps.events.models import EventType
from apps.events.services import emit

from .models import Attachment, Comment, Project, Task
from .permissions import can_view_task

PROJECT_FIELDS = ["name", "key", "product", "owner", "status", "description", "start_date", "end_date"]
TASK_FIELDS = [
    "title",
    "description",
    "project",
    "parent",
    "assignee",
    "status",
    "priority",
    "due_date",
    "estimate_hours",
    "labels",
    "external_ref",
]
POSITION_GAP = 1024.0
MENTION_RE = re.compile(r"(?<![\w@])@([a-z0-9][a-z0-9.-]*[a-z0-9]|[a-z0-9])", re.IGNORECASE)


# --------------------------------------------------------------------------- Projects


@transaction.atomic
def create_project(actor, form):
    project = form.save()
    audit.record(actor, "create", project, after=audit.snapshot(project, PROJECT_FIELDS))
    emit(EventType.PROJECT_CREATED, actor=actor, product=project.product, project_id=str(project.pk), key=project.key)
    return project


@transaction.atomic
def update_project(actor, project, form):
    before = audit.snapshot(Project.objects.get(pk=project.pk), PROJECT_FIELDS)
    project = form.save()
    after = audit.snapshot(project, PROJECT_FIELDS)
    changed = audit.diff(before, after)
    if changed:
        audit.record(actor, "update", project, before, after)
        emit(
            EventType.PROJECT_UPDATED,
            actor=actor,
            product=project.product,
            project_id=str(project.pk),
            changes={k: {"from": before[k], "to": after[k]} for k in changed},
        )
    return project


# --------------------------------------------------------------------------- Tasks


def actor_name(actor):
    return actor.full_name if actor else "An automation"


def task_payload(task, **extra):
    return {
        "task_id": str(task.pk),
        "key": task.key,
        "title": task.title,
        "project_id": str(task.project_id),
        "status": task.status,
        "priority": task.priority,
        "assignee_id": str(task.assignee_id) if task.assignee_id else None,
        **extra,
    }


def _next_position(project, status):
    top = Task.objects.filter(project=project, status=status).aggregate(m=Max("position"))["m"]
    return (top or 0) + POSITION_GAP


def _notify_assignee(actor, task):
    if task.assignee_id:
        notify(
            task.assignee,
            actor=actor,
            kind=Notification.Kind.ASSIGNED,
            text=f"{actor_name(actor)} assigned you {task.key}: {task.title}",
            url=task.get_absolute_url(),
            email_subject=f"[{task.key}] {task.title}",
            email_body=(
                f"{actor_name(actor)} assigned you a task.\n\n{task.key}: {task.title}\n"
                f"Due: {task.due_date or 'no date'}\n\n{settings.SITE_URL}{task.get_absolute_url()}\n"
            ),
        )


@transaction.atomic
def create_task(actor, *, labels=None, **fields):
    """Create a task. Numbers are allocated per project under a row lock so keys never collide."""
    project = Project.objects.select_for_update().get(pk=fields.pop("project").pk)
    project.task_counter += 1
    project.save(update_fields=["task_counter"])

    task = Task(project=project, number=project.task_counter, reporter=actor, **fields)
    task.position = _next_position(project, task.status)
    if task.status == Task.Status.DONE:
        task.completed_at = timezone.now()
    task.full_clean(exclude=["number"])
    task.save()
    if labels is not None:
        task.labels.set(labels)

    audit.record(actor, "create", task, after=audit.snapshot(task, TASK_FIELDS))
    emit(EventType.TASK_CREATED, actor=actor, product=project.product, **task_payload(task))
    if task.assignee_id:
        emit(EventType.TASK_ASSIGNED, actor=actor, product=project.product, **task_payload(task))
        _notify_assignee(actor, task)
    return task


@transaction.atomic
def update_task(actor, task, *, labels=None, **changes):
    """Apply field changes, then log what actually changed."""
    before = audit.snapshot(task, TASK_FIELDS)
    old_status, old_assignee = task.status, task.assignee_id

    for name, value in changes.items():
        setattr(task, name, value)
    if task.status != old_status:
        task.completed_at = timezone.now() if task.status == Task.Status.DONE else None
        task.position = _next_position(task.project, task.status)
    task.full_clean(exclude=["number"])
    task.save()
    if labels is not None:
        task.labels.set(labels)

    after = audit.snapshot(task, TASK_FIELDS)
    changed = audit.diff(before, after)
    if not changed:
        return task, set()

    product = task.project.product
    audit.record(actor, "update", task, before, after)
    emit(
        EventType.TASK_UPDATED,
        actor=actor,
        product=product,
        **task_payload(task, changes={k: {"from": before[k], "to": after[k]} for k in changed}),
    )
    if "status" in changed:
        emit(
            EventType.TASK_STATUS_CHANGED,
            actor=actor,
            product=product,
            **task_payload(task, from_status=old_status, to_status=task.status),
        )
    if "assignee" in changed:
        emit(
            EventType.TASK_ASSIGNED,
            actor=actor,
            product=product,
            **task_payload(task, previous_assignee_id=str(old_assignee) if old_assignee else None),
        )
        _notify_assignee(actor, task)
    return task, changed


@transaction.atomic
def move_task(actor, task, status, ordered_ids):
    """Board drag and drop: set the status, then renumber the target column in the given order."""
    if status != task.status:
        update_task(actor, task, status=status)
    column = {str(t.pk): t for t in Task.objects.filter(project=task.project, status=status)}
    ordered = [column[i] for i in ordered_ids if i in column]
    ordered += [t for i, t in column.items() if i not in set(ordered_ids)]
    for index, item in enumerate(ordered):
        item.position = (index + 1) * POSITION_GAP
    Task.objects.bulk_update(ordered, ["position"])
    return task


@transaction.atomic
def delete_task(actor, task):
    audit.record(actor, "delete", task, before=audit.snapshot(task, TASK_FIELDS))
    emit(EventType.TASK_DELETED, actor=actor, product=task.project.product, **task_payload(task))
    for attachment in Attachment.objects.filter(task__in=[task, *task.subtasks.all()]):
        attachment.file.delete(save=False)
    task.delete()


# --------------------------------------------------------------------------- Comments


def mentioned_users(body):
    handles = {m.lower() for m in MENTION_RE.findall(body or "")}
    if not handles:
        return User.objects.none()
    return User.objects.filter(handle__in=handles, is_active=True)


@transaction.atomic
def add_comment(actor, task, body):
    body = body.strip()
    if not body:
        raise ValidationError("Write something before posting.")
    comment = Comment.objects.create(task=task, author=actor, body=body)
    audit.record(actor, "create", comment, after={"body": body, "task": str(task.pk)})

    mentioned = [u for u in mentioned_users(body) if can_view_task(u, task)]
    emit(
        EventType.COMMENT_ADDED,
        actor=actor,
        product=task.project.product,
        **task_payload(task, comment_id=str(comment.pk), mentioned_ids=[str(u.pk) for u in mentioned]),
    )
    url = f"{task.get_absolute_url()}#comment-{comment.pk}"
    for person in mentioned:
        notify(
            person,
            actor=actor,
            kind=Notification.Kind.MENTION,
            text=f"{actor.full_name} mentioned you on {task.key}: {task.title}",
            url=url,
            email_subject=f"[{task.key}] {actor.full_name} mentioned you",
            email_body=f"{actor.full_name} wrote on {task.key} ({task.title}):\n\n{body}\n\n{settings.SITE_URL}{url}\n",
        )
    # Assignee and reporter hear about new comments in-app (no email) unless already mentioned.
    already = {u.pk for u in mentioned}
    for person in {task.assignee, task.reporter} - {None}:
        if person.pk not in already:
            notify(
                person,
                actor=actor,
                kind=Notification.Kind.COMMENT,
                text=f"{actor.full_name} commented on {task.key}: {task.title}",
                url=url,
            )
    return comment


@transaction.atomic
def edit_comment(actor, comment, body):
    body = body.strip()
    if not body:
        raise ValidationError("A comment can't be empty.")
    before = {"body": comment.body}
    comment.body = body
    comment.save(update_fields=["body", "updated_at"])
    audit.record(actor, "update", comment, before, {"body": body})
    return comment


@transaction.atomic
def delete_comment(actor, comment):
    audit.record(actor, "delete", comment, before={"body": comment.body, "task": str(comment.task_id)})
    comment.delete()


# --------------------------------------------------------------------------- Attachments


@transaction.atomic
def add_attachment(actor, task, upload):
    limit = settings.MAX_UPLOAD_MB * 1024 * 1024
    if upload.size > limit:
        raise ValidationError(f"Files can be up to {settings.MAX_UPLOAD_MB} MB.")
    attachment = Attachment(
        task=task,
        name=upload.name[:255],
        size=upload.size,
        content_type=(upload.content_type or "")[:120],
        uploaded_by=actor,
    )
    attachment.file.save(upload.name, upload, save=False)
    attachment.save()
    audit.record(actor, "create", attachment, after={"name": attachment.name, "size": attachment.size})
    emit(
        EventType.ATTACHMENT_ADDED,
        actor=actor,
        product=task.project.product,
        **task_payload(task, attachment_id=str(attachment.pk), name=attachment.name),
    )
    return attachment


@transaction.atomic
def delete_attachment(actor, attachment):
    audit.record(actor, "delete", attachment, before={"name": attachment.name, "task": str(attachment.task_id)})
    attachment.file.delete(save=False)
    attachment.delete()
