"""Read-side numbers for the dashboard and the weekly report.

Everything starts from visible_tasks/visible_projects, so a person only ever counts work they could open.
Counts are small (hundreds of tasks), so bucketing by day or week happens in Python, in local time.
"""

import datetime
import statistics
from dataclasses import dataclass

from django.db.models import Count, Q
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.permissions import visible_products
from apps.tasks.models import Project, Task
from apps.tasks.permissions import visible_projects, visible_tasks

DONE = Task.Status.DONE
OPEN_STATUSES = [s for s in Task.Status if s != DONE]


@dataclass(frozen=True)
class Period:
    slug: str
    label: str
    days: int
    bucket: str  # "day" or "week"

    @property
    def previous_label(self):
        return {"7d": "previous 7 days", "4w": "previous 4 weeks", "12w": "previous 12 weeks"}[self.slug]


PERIODS = {
    "7d": Period("7d", "Last 7 days", 7, "day"),
    "4w": Period("4w", "Last 4 weeks", 28, "week"),
    "12w": Period("12w", "Last 12 weeks", 84, "week"),
}
DEFAULT_PERIOD = "4w"


# --------------------------------------------------------------------------- Helpers


def start_of_day(date):
    return timezone.make_aware(datetime.datetime.combine(date, datetime.time.min))


def monday_of(date):
    return date - datetime.timedelta(days=date.weekday())


def nice_scale(max_value, ticks=4):
    """A round axis top and its gridlines: the smallest 1/2/5 step whose `ticks` multiples cover max_value."""
    step, magnitude = 1, 1
    while step * ticks < max_value:
        for factor in (1, 2, 5):
            step = factor * magnitude
            if step * ticks >= max_value:
                break
        else:
            magnitude *= 10
            step = magnitude
    top = step * ticks
    return top, [{"value": v, "pct": v / top * 100} for v in range(0, top + 1, step * 2)]


def format_duration(seconds):
    if seconds is None:
        return None
    hours = seconds / 3600
    if hours < 1:
        return "Under an hour"
    if hours < 24:
        return f"{round(hours)} h"
    days = hours / 24
    return f"{days:.1f} days" if days < 10 else f"{round(days)} days"


def resolve_product(user, slug):
    """The product a filter names, if the person may see it. Anything else means all their products."""
    if not slug:
        return None
    return visible_products(user).filter(slug=slug).first()


def scoped_tasks(user, product=None):
    qs = visible_tasks(user)
    return qs.filter(project__product=product) if product else qs


def scoped_projects(user, product=None):
    qs = visible_projects(user)
    return qs.filter(product=product) if product else qs


def _pct(value, top):
    return value / top * 100 if top else 0


# --------------------------------------------------------------------------- Dashboard


def buckets_for(period, today):
    """(start_date, end_date_exclusive, short label, long label) for each column, oldest first."""
    out = []
    if period.bucket == "day":
        for i in range(period.days - 1, -1, -1):
            d = today - datetime.timedelta(days=i)
            out.append((d, d + datetime.timedelta(days=1), d.strftime("%a"), f"{d:%A} {d.day} {d:%b}"))
    else:
        first = monday_of(today) - datetime.timedelta(weeks=period.days // 7 - 1)
        for i in range(period.days // 7):
            d = first + datetime.timedelta(weeks=i)
            out.append((d, d + datetime.timedelta(weeks=1), f"{d.day} {d:%b}", f"Week of {d.day} {d:%b}"))
    return out


def throughput(tasks, period, today):
    buckets = buckets_for(period, today)
    start = start_of_day(buckets[0][0])
    created = [timezone.localtime(t).date() for t in tasks.filter(created_at__gte=start).values_list("created_at", flat=True)]
    completed = [
        timezone.localtime(t).date()
        for t in tasks.filter(status=DONE, completed_at__gte=start).values_list("completed_at", flat=True)
    ]
    rows = []
    for lo, hi, label, long_label in buckets:
        rows.append(
            {
                "label": label,
                "long_label": long_label,
                "created": sum(1 for d in created if lo <= d < hi),
                "completed": sum(1 for d in completed if lo <= d < hi),
                "is_current": lo <= today < hi,
            }
        )
    top, ticks = nice_scale(max([r["created"] for r in rows] + [r["completed"] for r in rows] + [1]))
    for r in rows:
        r["created_pct"] = _pct(r["created"], top)
        r["completed_pct"] = _pct(r["completed"], top)
    return {
        "rows": rows,
        "ticks": ticks,
        "created_total": len(created),
        "completed_total": len(completed),
        "start": start,
    }


def status_breakdown(open_tasks):
    counts = dict(open_tasks.values_list("status").annotate(n=Count("id")))
    total = sum(counts.values())
    parts = []
    for status in OPEN_STATUSES:
        n = counts.get(status.value, 0)
        parts.append({"status": status.value, "label": status.label, "count": n, "share": _pct(n, total)})
    return {"parts": parts, "total": total}


def workload(open_tasks, completed_in_period, today):
    open_by = {
        row["assignee"]: row
        for row in open_tasks.values("assignee").annotate(
            total=Count("id"), overdue=Count("id", filter=Q(due_date__lt=today))
        )
    }
    done_by = dict(completed_in_period.values_list("assignee").annotate(n=Count("id")))
    people = User.objects.in_bulk([pk for pk in set(open_by) | set(done_by) if pk])
    rows = []
    for pk in set(open_by) | set(done_by):
        row = open_by.get(pk, {"total": 0, "overdue": 0})
        rows.append(
            {
                "user": people.get(pk),
                "open": row["total"],
                "overdue": row["overdue"],
                "on_time": row["total"] - row["overdue"],
                "completed": done_by.get(pk, 0),
            }
        )
    # Unassigned last; everyone else by how much is on their plate.
    rows.sort(key=lambda r: (r["user"] is None, -r["open"], -r["completed"], r["user"].full_name if r["user"] else ""))
    top = max([r["open"] for r in rows] + [1])
    for r in rows:
        r["overdue_pct"] = _pct(r["overdue"], top)
        r["on_time_pct"] = _pct(r["on_time"], top)
    return rows


def project_health(projects, period_start, today):
    projects = (
        projects.exclude(status__in=[Project.Status.ARCHIVED, Project.Status.COMPLETED])
        .annotate(
            total=Count("tasks", distinct=True),
            done=Count("tasks", filter=Q(tasks__status=DONE), distinct=True),
            overdue=Count("tasks", filter=Q(tasks__due_date__lt=today) & ~Q(tasks__status=DONE), distinct=True),
            done_period=Count(
                "tasks", filter=Q(tasks__status=DONE, tasks__completed_at__gte=period_start), distinct=True
            ),
        )
        .order_by("product__order", "product__name", "name")
    )
    rows = []
    for p in projects:
        p.open = p.total - p.done
        p.progress = _pct(p.done, p.total)
        p.past_end = bool(p.end_date and p.end_date < today and p.open)
        rows.append(p)
    return rows


def dashboard(user, product=None, period=None):
    period = period or PERIODS[DEFAULT_PERIOD]
    today = timezone.localdate()
    now = timezone.now()
    tasks = scoped_tasks(user, product)
    open_tasks = tasks.exclude(status=DONE)

    flow = throughput(tasks, period, today)
    start = flow["start"]
    prev_start = start - datetime.timedelta(days=period.days)
    completed = tasks.filter(status=DONE, completed_at__gte=start)
    completed_prev = tasks.filter(status=DONE, completed_at__gte=prev_start, completed_at__lt=start).count()

    lead_times = [(done - made).total_seconds() for made, done in completed.values_list("created_at", "completed_at")]
    overdue = open_tasks.filter(due_date__lt=today)

    return {
        "period": period,
        "product": product,
        "today": today,
        "generated_at": now,
        "summary": {
            "open": open_tasks.count(),
            "overdue": overdue.count(),
            "unassigned": open_tasks.filter(assignee__isnull=True).count(),
            "completed": flow["completed_total"],
            "completed_prev": completed_prev,
            "completed_delta": flow["completed_total"] - completed_prev,
            "created": flow["created_total"],
            "lead_time": format_duration(statistics.median(lead_times)) if lead_times else None,
            "lead_time_n": len(lead_times),
        },
        "throughput": flow,
        "status": status_breakdown(open_tasks),
        "workload": workload(open_tasks, completed, today),
        "projects": project_health(scoped_projects(user, product), start, today),
        "overdue_tasks": list(overdue.order_by("due_date", "project__key", "number")[:8]),
        "overdue_more": max(overdue.count() - 8, 0),
    }


# --------------------------------------------------------------------------- Weekly report


def week_bounds(date):
    monday = monday_of(date)
    return monday, monday + datetime.timedelta(days=7)


def weekly(user, week_start, product=None):
    """What happened in one Monday-to-Sunday week, plus what's late and what's coming up as of now."""
    today = timezone.localdate()
    monday, next_monday = week_bounds(week_start)
    start, end = start_of_day(monday), start_of_day(next_monday)
    tasks = scoped_tasks(user, product)
    open_tasks = tasks.exclude(status=DONE)

    completed = list(
        tasks.filter(status=DONE, completed_at__gte=start, completed_at__lt=end).order_by(
            "project__product__order", "project__key", "completed_at"
        )
    )
    created = tasks.filter(created_at__gte=start, created_at__lt=end)

    by_project = {}
    for t in completed:
        by_project.setdefault(t.project, []).append(t)

    by_person = {}
    for t in completed:
        by_person[t.assignee] = by_person.get(t.assignee, 0) + 1
    people = sorted(by_person.items(), key=lambda kv: (kv[0] is None, -kv[1], kv[0].full_name if kv[0] else ""))

    # "Coming up" is the week after the one being reported, or the next 7 days if that's already past.
    upcoming_from = max(next_monday, today)
    upcoming_to = upcoming_from + datetime.timedelta(days=7)
    is_current = monday <= today < next_monday

    return {
        "product": product,
        "week_start": monday,
        "week_end": next_monday - datetime.timedelta(days=1),
        "prev_week": monday - datetime.timedelta(days=7),
        "next_week": next_monday if next_monday <= today else None,
        "is_current": is_current,
        "today": today,
        "summary": {
            "completed": len(completed),
            "created": created.count(),
            "open": open_tasks.count(),
            "overdue": open_tasks.filter(due_date__lt=today).count(),
        },
        "completed_by_project": list(by_project.items()),
        "completed_by_person": people,
        "created": list(created.order_by("project__key", "number")[:50]),
        "overdue": list(open_tasks.filter(due_date__lt=today).order_by("due_date", "project__key", "number")),
        "upcoming": list(
            open_tasks.filter(due_date__gte=upcoming_from, due_date__lt=upcoming_to).order_by("due_date", "project__key")
        ),
        "upcoming_from": upcoming_from,
        "upcoming_to": upcoming_to - datetime.timedelta(days=1),
    }
