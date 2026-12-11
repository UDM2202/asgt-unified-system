import csv
import datetime
import io

import pytest
from django.core import mail
from django.urls import reverse
from django.utils import timezone

from apps.reports import metrics
from apps.reports.tasks import send_weekly_reports, weekly_email
from apps.tasks import services
from apps.tasks.models import Project, Task


def backdate(task, *, created_days_ago=0, completed_days_ago=None):
    now = timezone.now()
    fields = {"created_at": now - datetime.timedelta(days=created_days_ago)}
    if completed_days_ago is not None:
        fields.update(status=Task.Status.DONE, completed_at=now - datetime.timedelta(days=completed_days_ago))
    Task.objects.filter(pk=task.pk).update(**fields)
    task.refresh_from_db()
    return task


# --------------------------------------------------------------------------- Helpers


@pytest.mark.parametrize(
    "max_value, top, ticks",
    [(0, 4, [0, 2, 4]), (3, 4, [0, 2, 4]), (7, 8, [0, 4, 8]), (30, 40, [0, 20, 40]), (45, 80, [0, 40, 80])],
)
def test_nice_scale(max_value, top, ticks):
    got_top, got_ticks = metrics.nice_scale(max_value)
    assert got_top == top
    assert [t["value"] for t in got_ticks] == ticks


def test_format_duration():
    assert metrics.format_duration(600) == "Under an hour"
    assert metrics.format_duration(5 * 3600) == "5 h"
    assert metrics.format_duration(36 * 3600) == "1.5 days"
    assert metrics.format_duration(15 * 86400) == "15 days"


def test_week_buckets_start_on_monday():
    wednesday = datetime.date(2026, 12, 9)
    buckets = metrics.buckets_for(metrics.PERIODS["4w"], wednesday)
    assert len(buckets) == 4
    assert buckets[-1][0] == datetime.date(2026, 12, 7)
    assert all(lo.weekday() == 0 for lo, *_ in buckets)


# --------------------------------------------------------------------------- Dashboard


def test_dashboard_counts(manager, project, staff):
    services.create_task(manager, project=project, title="Open one", assignee=staff)
    late = services.create_task(manager, project=project, title="Late one")
    Task.objects.filter(pk=late.pk).update(due_date=timezone.localdate() - datetime.timedelta(days=3))
    done = services.create_task(manager, project=project, title="Done one", assignee=staff)
    backdate(done, created_days_ago=4, completed_days_ago=1)
    old = services.create_task(manager, project=project, title="Done long ago", assignee=staff)
    backdate(old, created_days_ago=90, completed_days_ago=80)  # before the previous period too

    data = metrics.dashboard(manager, period=metrics.PERIODS["4w"])
    s = data["summary"]
    assert s["open"] == 2
    assert s["overdue"] == 1
    assert s["unassigned"] == 1
    assert s["completed"] == 1
    assert s["completed_delta"] == 1
    assert s["lead_time"] == "3.0 days"
    assert sum(r["completed"] for r in data["throughput"]["rows"]) == 1

    people = {(r["user"].email if r["user"] else None): r for r in data["workload"]}
    assert people[staff.email]["open"] == 1 and people[staff.email]["completed"] == 1
    assert people[None]["overdue"] == 1
    assert data["workload"][-1]["user"] is None  # Unassigned sorts last
    assert [p.key for p in data["projects"]] == ["LCE"]
    assert data["projects"][0].open == 2


def test_dashboard_is_scoped_to_visible_products(client_for, manager, staff, project, prepj_project):
    services.create_task(manager, project=project, title="Mine to see")
    services.create_task(manager, project=prepj_project, title="Not for staff")
    data = metrics.dashboard(staff)
    assert data["summary"]["open"] == 1
    assert [p.key for p in data["projects"]] == ["LCE"]
    # A product the person can't see is ignored, not leaked.
    assert metrics.resolve_product(staff, "prep-j") is None

    html = client_for(staff).get(reverse("reports:dashboard") + "?product=prep-j").content.decode()
    assert "Not for staff" not in html and "QB" not in html


def test_dashboard_product_filter(manager, project, prepj_project, prepj):
    services.create_task(manager, project=project, title="SDH work")
    services.create_task(manager, project=prepj_project, title="PREP J work")
    data = metrics.dashboard(manager, product=prepj)
    assert data["summary"]["open"] == 1
    assert [p.key for p in data["projects"]] == ["QB"]


def test_dashboard_page_and_partial(client_for, manager, task, htmx):
    c = client_for(manager)
    page = c.get(reverse("reports:dashboard") + "?period=7d")
    assert page.status_code == 200
    html = page.content.decode()
    assert "Created and completed, by day" in html and 'id="dashboard-body"' in html

    partial = c.get(reverse("reports:dashboard") + "?period=12w", HTTP_HX_TARGET="dashboard-body", **htmx)
    body = partial.content.decode()
    assert "by week" in body and "<html" not in body


def test_dashboard_ignores_unknown_period(client_for, manager):
    response = client_for(manager).get(reverse("reports:dashboard") + "?period=forever")
    assert response.status_code == 200
    assert response.context["period"].slug == metrics.DEFAULT_PERIOD


def test_dashboard_needs_login(client):
    assert client.get(reverse("reports:dashboard")).status_code == 302


# --------------------------------------------------------------------------- Weekly report


def test_weekly_report(manager, project, staff):
    today = timezone.localdate()
    monday = metrics.monday_of(today)
    done = services.create_task(manager, project=project, title="Shipped it", assignee=staff)
    backdate(done, created_days_ago=10, completed_days_ago=0)
    last_week = services.create_task(manager, project=project, title="Shipped earlier")
    backdate(last_week, created_days_ago=20, completed_days_ago=(today - monday).days + 2)
    soon = services.create_task(manager, project=project, title="Due soon")
    Task.objects.filter(pk=soon.pk).update(due_date=monday + datetime.timedelta(days=8))

    r = metrics.weekly(manager, today)
    assert r["is_current"] and r["next_week"] is None
    assert r["summary"]["completed"] == 1
    assert [t.title for _, tasks in r["completed_by_project"] for t in tasks] == ["Shipped it"]
    assert r["completed_by_person"] == [(staff, 1)]
    assert soon in r["upcoming"]

    prev = metrics.weekly(manager, today - datetime.timedelta(days=7))
    assert [t.title for _, tasks in prev["completed_by_project"] for t in tasks] == ["Shipped earlier"]
    assert prev["next_week"] == monday


def test_weekly_page(client_for, staff, task):
    c = client_for(staff)
    response = c.get(reverse("reports:weekly"))
    assert response.status_code == 200
    assert "Overdue now" in response.content.decode()
    # A future week, or nonsense, falls back to this week.
    future = (timezone.localdate() + datetime.timedelta(days=30)).isoformat()
    assert c.get(reverse("reports:weekly") + f"?week={future}").context["is_current"]
    assert c.get(reverse("reports:weekly") + "?week=garbage").context["is_current"]


def test_weekly_email_only_to_opted_in(manager, staff, project):
    done = services.create_task(manager, project=project, title="Finished last week", assignee=staff)
    backdate(done, created_days_ago=12, completed_days_ago=timezone.localdate().weekday() + 3)
    staff.weekly_report = True
    staff.save()
    mail.outbox.clear()  # drop the assignment email

    assert send_weekly_reports() == 1
    assert len(mail.outbox) == 1
    message = mail.outbox[0]
    assert message.to == [staff.email]
    assert "Finished last week" in message.body
    assert "/reports/weekly/?week=" in message.body


def test_weekly_email_respects_product_access(manager, staff, project, prepj_project):
    services.create_task(manager, project=prepj_project, title="Hidden from staff", due_date=timezone.localdate() - datetime.timedelta(days=1))
    _, body = weekly_email(staff, timezone.localdate() - datetime.timedelta(days=7))
    assert "Hidden from staff" not in body


def test_profile_toggles_weekly_report(client_for, staff):
    c = client_for(staff)
    c.post(reverse("accounts:profile"), {"full_name": staff.full_name, "phone": "", "weekly_report": "on"})
    staff.refresh_from_db()
    assert staff.weekly_report


# --------------------------------------------------------------------------- CSV export


def _rows(response):
    text = response.content.decode("utf-8-sig")
    return list(csv.reader(io.StringIO(text)))


def test_csv_export(client_for, manager, staff, project, prepj_project):
    services.create_task(manager, project=project, title="=HYPERLINK(\"http://evil\")", assignee=staff, priority="high")
    services.create_task(manager, project=project, title="Low one", priority="low")
    services.create_task(manager, project=prepj_project, title="Other product")

    response = client_for(staff).get(reverse("reports:tasks_csv"))
    assert response["Content-Type"].startswith("text/csv")
    assert "attachment" in response["Content-Disposition"]
    rows = _rows(response)
    assert rows[0][0] == "Key"
    titles = {r[1] for r in rows[1:]}
    assert "Other product" not in titles
    assert "'=HYPERLINK(\"http://evil\")" in titles  # neutralised formula

    high = _rows(client_for(staff).get(reverse("reports:tasks_csv") + "?priority=high"))
    assert len(high) == 2 and high[1][5] == "High"


def test_csv_export_project_scope(client_for, manager, staff, project, prepj_project):
    services.create_task(manager, project=project, title="In LCE")
    Project.objects.filter(pk=project.pk).update(status=Project.Status.ARCHIVED)
    rows = _rows(client_for(manager).get(reverse("reports:tasks_csv") + "?project=LCE"))
    assert [r[1] for r in rows[1:]] == ["In LCE"]
    assert client_for(staff).get(reverse("reports:tasks_csv") + "?project=QB").status_code == 404


def test_csv_export_rejects_bad_filters(client_for, manager, task):
    assert client_for(manager).get(reverse("reports:tasks_csv") + "?status=nonsense").status_code == 400


def test_task_list_links_to_csv(client_for, manager, task):
    html = client_for(manager).get(reverse("tasks:task_list") + "?status=open&page=1").content.decode()
    assert reverse("reports:tasks_csv") + "?status=open" in html
