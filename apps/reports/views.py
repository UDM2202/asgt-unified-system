import csv
import datetime

from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, render
from django.utils import timezone

from apps.accounts.permissions import visible_products
from apps.tasks.forms import TaskFilterForm
from apps.tasks.permissions import visible_projects, visible_tasks
from apps.tasks.queries import filter_tasks

from . import metrics


@login_required
def dashboard(request):
    product = metrics.resolve_product(request.user, request.GET.get("product"))
    period = metrics.PERIODS.get(request.GET.get("period"), metrics.PERIODS[metrics.DEFAULT_PERIOD])
    ctx = metrics.dashboard(request.user, product=product, period=period)
    ctx.update(
        nav_section="dashboard",
        products=visible_products(request.user),
        periods=metrics.PERIODS.values(),
    )
    template = "reports/_dashboard_body.html" if request.headers.get("HX-Target") == "dashboard-body" else "reports/dashboard.html"
    return render(request, template, ctx)


@login_required
def weekly(request):
    product = metrics.resolve_product(request.user, request.GET.get("product"))
    today = timezone.localdate()
    try:
        week = datetime.date.fromisoformat(request.GET.get("week", ""))
    except ValueError:
        week = today
    week = min(week, today)
    ctx = metrics.weekly(request.user, week, product=product)
    ctx.update(nav_section="reports", products=visible_products(request.user))
    return render(request, "reports/weekly.html", ctx)


# --------------------------------------------------------------------------- CSV export

CSV_COLUMNS = [
    "Key", "Title", "Project", "Product", "Status", "Priority", "Assignee", "Reporter",
    "Due date", "Estimate (hours)", "Labels", "Parent", "Created", "Completed", "Link",
]


def _cell(value):
    """Spreadsheet apps run cells that start with these characters as formulas. Quote them so they stay text."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _when(dt):
    return timezone.localtime(dt).strftime("%Y-%m-%d %H:%M") if dt else ""


@login_required
def tasks_csv(request):
    """The All tasks list as a CSV, with the same filters the page has."""
    qs = visible_tasks(request.user)
    project = None
    if key := request.GET.get("project"):
        # Same scoping as a project's own list, which works for archived projects too.
        project = get_object_or_404(visible_projects(request.user), key=key.upper())
        qs = qs.filter(project=project)
    form = TaskFilterForm(request.GET or None, user=request.user, fixed_project=project)
    if form.is_bound and not form.is_valid():
        # Never fall back to "everything" when a filter doesn't make sense.
        return HttpResponseBadRequest("Those filters aren't valid. Go back to the task list and try again.")
    data = form.cleaned_data if form.is_bound else {}
    qs = filter_tasks(qs, data, request.user).prefetch_related("labels")

    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="asgt-tasks-{timezone.localdate():%Y-%m-%d}.csv"'
    response.write("\ufeff")  # BOM, so Excel reads the file as UTF-8
    writer = csv.writer(response)
    writer.writerow(CSV_COLUMNS)
    for t in qs:
        writer.writerow(
            [
                _cell(v)
                for v in (
                    t.key,
                    t.title,
                    t.project.name,
                    t.project.product.name,
                    t.get_status_display(),
                    t.get_priority_display(),
                    t.assignee.full_name if t.assignee else "",
                    t.reporter.full_name if t.reporter else "",
                    t.due_date.isoformat() if t.due_date else "",
                    t.estimate_hours if t.estimate_hours is not None else "",
                    ", ".join(label.name for label in t.labels.all()),
                    t.parent.key if t.parent else "",
                    _when(t.created_at),
                    _when(t.completed_at),
                    request.build_absolute_uri(t.get_absolute_url()),
                )
            ]
        )
    return response
