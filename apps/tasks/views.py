import datetime
import uuid

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Count
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.accounts.permissions import manager_required
from apps.core.http import modal_done, toast_response, with_toast

from . import services
from .forms import LabelForm, ProjectForm, TaskFilterForm, TaskForm, assignable_users
from .models import Attachment, Comment, Label, Project, Task
from .permissions import (
    can_create_task,
    can_delete_attachment,
    can_delete_comment,
    can_delete_task,
    can_edit_comment,
    can_edit_task,
    can_view_project,
    can_view_task,
    visible_projects,
    visible_tasks,
)
from .queries import activity, filter_tasks, project_progress, with_counts


def _is_htmx(request):
    return request.headers.get("HX-Request") == "true"


def _get_project(request, key):
    project = get_object_or_404(Project.objects.select_related("product", "owner"), key=key.upper())
    if not can_view_project(request.user, project):
        raise Http404
    return project


def _get_task(request, key):
    project_key, _, number = key.upper().rpartition("-")
    if not number.isdigit():
        raise Http404
    task = get_object_or_404(visible_tasks(request.user), project__key=project_key, number=int(number))
    return task


def _require(allowed):
    if not allowed:
        raise PermissionDenied


# --------------------------------------------------------------------------- My work


@login_required
def my_work(request):
    today = timezone.localdate()
    week_end = today + datetime.timedelta(days=7)
    mine = with_counts(visible_tasks(request.user).filter(assignee=request.user))
    open_tasks = list(mine.exclude(status=Task.Status.DONE).order_by("due_date", "position"))

    groups = [
        ("Overdue", [t for t in open_tasks if t.due_date and t.due_date < today]),
        ("Due today", [t for t in open_tasks if t.due_date == today]),
        ("Next 7 days", [t for t in open_tasks if t.due_date and today < t.due_date <= week_end]),
        ("Later", [t for t in open_tasks if t.due_date and t.due_date > week_end]),
        ("No due date", [t for t in open_tasks if not t.due_date]),
    ]
    done_recent = mine.filter(status=Task.Status.DONE, completed_at__gte=timezone.now() - datetime.timedelta(days=7))
    summary = {
        "open": len(open_tasks),
        "overdue": len(groups[0][1]),
        "in_review": sum(1 for t in open_tasks if t.status == Task.Status.IN_REVIEW),
        "done_week": done_recent.count(),
        "reported_open": visible_tasks(request.user)
        .filter(reporter=request.user)
        .exclude(status=Task.Status.DONE)
        .exclude(assignee=request.user)
        .count(),
    }
    return render(
        request,
        "tasks/my_work.html",
        {
            "groups": [g for g in groups if g[1]],
            "summary": summary,
            "done_recent": done_recent.order_by("-completed_at")[:8],
            "today": today,
            "nav_section": "my_work",
        },
    )


# --------------------------------------------------------------------------- Task list


@login_required
def task_list(request):
    form = TaskFilterForm(request.GET or None, user=request.user)
    data = form.cleaned_data if form.is_bound and form.is_valid() else {}
    qs = filter_tasks(with_counts(visible_tasks(request.user)), data, request.user)
    page = Paginator(qs, 50).get_page(request.GET.get("page"))
    ctx = {"form": form, "page": page, "nav_section": "tasks", "show_project": True}
    if _is_htmx(request) and request.headers.get("HX-Target") == "task-results":
        return render(request, "tasks/_task_table.html", ctx)
    return render(request, "tasks/task_list.html", ctx)


# --------------------------------------------------------------------------- Projects


@login_required
def project_list(request):
    status = request.GET.get("status", "current")
    projects = project_progress(visible_projects(request.user))
    if status == "current":
        projects = projects.exclude(status__in=[Project.Status.ARCHIVED, Project.Status.COMPLETED])
    elif status in Project.Status.values:
        projects = projects.filter(status=status)
    projects = projects.order_by("product__order", "product__name", "name")
    by_product = {}
    for p in projects:
        by_product.setdefault(p.product, []).append(p)
    return render(
        request,
        "tasks/project_list.html",
        {"by_product": by_product, "status": status, "statuses": Project.Status.choices, "nav_section": "projects"},
    )


@login_required
@manager_required
def project_create(request):
    form = ProjectForm(request.POST or None, user=request.user, initial={"owner": request.user})
    if request.method == "POST" and form.is_valid():
        project = services.create_project(request.user, form)
        messages.success(request, f"Project {project.key} created")
        response = HttpResponse(status=204)
        response["HX-Redirect"] = project.get_absolute_url()
        return response
    return render(request, "tasks/_project_modal.html", {"form": form})


@login_required
@manager_required
def project_edit(request, key):
    project = _get_project(request, key)
    form = ProjectForm(request.POST or None, instance=project, user=request.user)
    if request.method == "POST" and form.is_valid():
        services.update_project(request.user, project, form)
        return modal_done(request, "Project saved")
    return render(request, "tasks/_project_modal.html", {"form": form, "project": project})


def _project_header(request, project):
    stats = project_progress(Project.objects.filter(pk=project.pk)).values("total", "done", "overdue")[0]
    return {"project": project, "current_project": project, "stats": stats, "nav_section": "project"}


@login_required
def project_board(request, key):
    project = _get_project(request, key)
    assignee = request.GET.get("assignee", "")
    tasks = with_counts(visible_tasks(request.user).filter(project=project))
    if assignee == "me":
        tasks = tasks.filter(assignee=request.user)
    elif assignee == "none":
        tasks = tasks.filter(assignee__isnull=True)
    elif assignee:
        tasks = tasks.filter(assignee__handle=assignee)
    tasks = tasks.order_by("position", "created_at")
    columns = [{"status": value, "label": label, "tasks": []} for value, label in Task.Status.choices]
    index = {c["status"]: c for c in columns}
    for t in tasks:
        t.can_move = can_edit_task(request.user, t)
        index[t.status]["tasks"].append(t)
    ctx = {
        **_project_header(request, project),
        "columns": columns,
        "view": "board",
        "assignee": assignee,
        "people": assignable_users(project),
        "can_create": can_create_task(request.user, project),
    }
    return render(request, "tasks/project_board.html", ctx)


@login_required
def project_tasks(request, key):
    project = _get_project(request, key)
    form = TaskFilterForm(request.GET or None, user=request.user, fixed_project=project)
    data = form.cleaned_data if form.is_bound and form.is_valid() else {}
    qs = filter_tasks(with_counts(visible_tasks(request.user).filter(project=project)), data, request.user)
    page = Paginator(qs, 50).get_page(request.GET.get("page"))
    ctx = {**_project_header(request, project), "form": form, "page": page, "view": "list", "show_project": False}
    if _is_htmx(request) and request.headers.get("HX-Target") == "task-results":
        return render(request, "tasks/_task_table.html", ctx)
    return render(request, "tasks/project_tasks.html", ctx)


# --------------------------------------------------------------------------- Task CRUD


@login_required
def task_create(request):
    initial = {}
    project = None
    if key := request.GET.get("project") or request.POST.get("project_key"):
        project = Project.objects.filter(key=key.upper()).first()
        if project and can_view_project(request.user, project):
            initial["project"] = project
        else:
            project = None
    if status := request.GET.get("status"):
        initial["status"] = status
    if parent_key := request.GET.get("parent"):
        parent = _get_task(request, parent_key)
        initial.update(parent=parent, project=parent.project)
        project = parent.project

    if request.method == "POST":
        form = TaskForm(request.POST, user=request.user)
        chosen = form.data.get("project")
        if chosen:
            project = Project.objects.filter(pk=chosen).first() if _is_uuid(chosen) else None
            form.fields["assignee"].queryset = assignable_users(project)
        if form.is_valid():
            data = dict(form.cleaned_data)
            labels = data.pop("labels")
            task = services.create_task(request.user, labels=labels, **data)
            response = HttpResponse(status=204)
            if request.POST.get("next") == "stay":
                response["HX-Refresh"] = "true"
                messages.success(request, f"{task.key} created")
            else:
                response["HX-Redirect"] = task.get_absolute_url()
            return response
    else:
        form = TaskForm(initial=initial, user=request.user, project=project)
    return render(
        request,
        "tasks/_task_modal.html",
        {"form": form, "parent": initial.get("parent"), "stay": request.GET.get("stay") or request.POST.get("next")},
    )


def _is_uuid(value):
    try:
        uuid.UUID(str(value))
        return True
    except ValueError:
        return False


@login_required
def task_detail(request, key):
    task = _get_task(request, key)
    ctx = _task_context(request, task)
    return render(request, "tasks/task_detail.html", ctx)


def _task_context(request, task):
    return {
        "task": task,
        "project": task.project,
        "current_project": task.project,
        "subtasks": with_counts(task.subtasks.select_related("assignee", "project")).order_by("status", "position"),
        "attachments": task.attachments.select_related("uploaded_by"),
        "activity": activity(task),
        "can_edit": can_edit_task(request.user, task),
        "can_delete": can_delete_task(request.user, task),
        "can_create_subtask": not task.parent_id and can_create_task(request.user, task.project),
        "people": assignable_users(task.project),
        "labels": Label.objects.all(),
        "statuses": Task.Status.choices,
        "priorities": Task.Priority.choices,
        "nav_section": "project",
    }


# Fields that can be edited one at a time from the task page.
INLINE_FIELDS = {"status", "priority", "assignee", "due_date", "estimate_hours", "labels", "external_ref", "title", "description"}


@login_required
@require_POST
def task_update_field(request, key, field):
    task = _get_task(request, key)
    _require(can_edit_task(request.user, task))
    if field not in INLINE_FIELDS:
        raise Http404

    form = TaskForm(instance=task, user=request.user, project=task.project)
    form_field = form.fields[field]
    raw = request.POST.getlist(field) if field == "labels" else request.POST.get(field, "")
    try:
        value = form_field.clean(raw)
        if field == "assignee" and value and not assignable_users(task.project).filter(pk=value.pk).exists():
            raise ValidationError(f"{value.full_name} doesn't have access to {task.project.product.name}.")
        if field == "labels":
            services.update_task(request.user, task, labels=list(value))
        else:
            services.update_task(request.user, task, **{field: value})
    except ValidationError as exc:
        return toast_response("; ".join(exc.messages), status=422, tone="error")

    task.refresh_from_db()
    ctx = _task_context(request, task)
    template = "tasks/_task_main.html" if field in ("title", "description") else "tasks/_task_panel.html"
    response = render(request, template, ctx)
    # Keep the activity timeline in sync with an out-of-band swap.
    response.content += render(request, "tasks/_activity.html", {**ctx, "oob": True}).content
    return with_toast(response, "Saved") if field not in ("title", "description") else response


@login_required
@require_POST
def task_move(request, key):
    """Kanban drop target: body has status and the target column's task ids in order."""
    task = _get_task(request, key)
    _require(can_edit_task(request.user, task))
    status = request.POST.get("status")
    if status not in Task.Status.values:
        return toast_response("Unknown status.", status=400, tone="error")
    ordered = [i for i in request.POST.get("order", "").split(",") if i]
    old = task.status
    services.move_task(request.user, task, status, ordered)
    if old != status:
        return toast_response(f"{task.key} moved to {Task.Status(status).label}")
    return HttpResponse(status=204)


@login_required
@require_POST
def task_delete(request, key):
    task = _get_task(request, key)
    _require(can_delete_task(request.user, task))
    project_url = task.project.get_absolute_url()
    label = task.key
    services.delete_task(request.user, task)
    messages.success(request, f"{label} deleted")
    response = HttpResponse(status=204)
    response["HX-Redirect"] = project_url
    return response


# --------------------------------------------------------------------------- Comments


@login_required
@require_POST
def comment_create(request, key):
    task = _get_task(request, key)
    try:
        comment = services.add_comment(request.user, task, request.POST.get("body", ""))
    except ValidationError as exc:
        return toast_response(exc.messages[0], status=422, tone="error")
    item = {"kind": "comment", "at": comment.created_at, "actor": request.user, "comment": comment}
    return render(request, "tasks/_activity_item.html", {"item": item, "task": task, "fresh": True})


@login_required
def comment_edit(request, pk):
    comment = get_object_or_404(Comment.objects.select_related("task__project", "author"), pk=pk)
    _require(can_view_task(request.user, comment.task) and can_edit_comment(request.user, comment))
    if request.method == "POST":
        try:
            services.edit_comment(request.user, comment, request.POST.get("body", ""))
        except ValidationError as exc:
            return toast_response(exc.messages[0], status=422, tone="error")
        item = {"kind": "comment", "at": comment.created_at, "actor": comment.author, "comment": comment}
        return render(request, "tasks/_activity_item.html", {"item": item, "task": comment.task})
    return render(request, "tasks/_comment_edit.html", {"comment": comment, "task": comment.task})


@login_required
@require_POST
def comment_delete(request, pk):
    comment = get_object_or_404(Comment.objects.select_related("task__project"), pk=pk)
    _require(can_view_task(request.user, comment.task) and can_delete_comment(request.user, comment))
    services.delete_comment(request.user, comment)
    return toast_response("Comment deleted", status=200)


# --------------------------------------------------------------------------- Attachments


@login_required
@require_POST
def attachment_upload(request, key):
    task = _get_task(request, key)
    files = request.FILES.getlist("files")
    if not files:
        return toast_response("Choose a file to upload.", status=422, tone="error")
    errors = []
    for f in files:
        try:
            services.add_attachment(request.user, task, f)
        except ValidationError as exc:
            errors.append(f"{f.name}: {exc.messages[0]}")
    ctx = _task_context(request, task)
    response = render(request, "tasks/_attachments.html", ctx)
    if errors:
        return with_toast(response, " ".join(errors), tone="error")
    return with_toast(response, "File attached" if len(files) == 1 else f"{len(files)} files attached")


@login_required
def attachment_download(request, pk):
    attachment = get_object_or_404(Attachment.objects.select_related("task__project"), pk=pk)
    _require(can_view_task(request.user, attachment.task))
    try:
        handle = attachment.file.open("rb")
    except FileNotFoundError:
        raise Http404("The file is missing from storage.")
    inline = attachment.content_type.startswith("image/") or attachment.content_type == "application/pdf"
    return FileResponse(handle, as_attachment=not inline, filename=attachment.name)


@login_required
@require_POST
def attachment_delete(request, pk):
    attachment = get_object_or_404(Attachment.objects.select_related("task__project"), pk=pk)
    _require(can_view_task(request.user, attachment.task) and can_delete_attachment(request.user, attachment))
    task = attachment.task
    services.delete_attachment(request.user, attachment)
    return with_toast(render(request, "tasks/_attachments.html", _task_context(request, task)), "File removed")


# --------------------------------------------------------------------------- Labels


@login_required
@manager_required
def label_list(request):
    form = LabelForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"Label “{form.instance.name}” added")
        return redirect("tasks:label_list")
    labels = Label.objects.annotate(usage=Count("tasks"))
    return render(request, "tasks/labels.html", {"form": form, "labels": labels, "nav_section": None})


@login_required
@manager_required
@require_POST
def label_delete(request, pk):
    label = get_object_or_404(Label, pk=pk)
    label.delete()
    messages.success(request, f"Label “{label.name}” deleted")
    return redirect("tasks:label_list")

