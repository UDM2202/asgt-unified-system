"""Go-live tooling: login throttling, failure alerts, the backup check and the task importer."""

import datetime
import io
import os
import time

import pytest
from django.core import mail
from django.core.management import CommandError, call_command
from django.urls import reverse
from django.utils import timezone

from apps.automations.models import AutomationRule, AutomationRun, Trigger
from apps.core.models import Notification
from apps.core.tasks import check_backups
from apps.events.models import Event, EventType
from apps.tasks import services
from apps.tasks.models import Label, Project, Task
from asgt_hub.celery import email_admins_on_failure

PASSWORD = "a-long-test-password"


# --------------------------------------------------------------------------- Login throttling


def _login(client, email, password, ip="203.0.113.5"):
    return client.post(reverse("accounts:login"), {"email": email, "password": password}, REMOTE_ADDR=ip)


def test_login_locks_after_repeated_failures(client, staff, settings):
    settings.LOGIN_MAX_FAILURES = 3
    for _ in range(3):
        assert _login(client, staff.email, "wrong").status_code == 200
    response = _login(client, staff.email, PASSWORD)  # right password, but locked
    assert response.status_code == 429
    assert "Too many failed attempts" in response.content.decode()
    assert "_auth_user_id" not in client.session


def test_successful_login_clears_failures(client, staff, settings):
    settings.LOGIN_MAX_FAILURES = 3
    _login(client, staff.email, "wrong")
    _login(client, staff.email, "wrong")
    assert _login(client, staff.email, PASSWORD).status_code == 302
    client.logout()
    _login(client, staff.email, "wrong")
    _login(client, staff.email, "wrong")
    assert _login(client, staff.email, PASSWORD).status_code == 302


def test_password_reset_lifts_the_lock(client, staff, settings):
    from django.contrib.auth.tokens import default_token_generator
    from django.utils.encoding import force_bytes
    from django.utils.http import urlsafe_base64_encode

    settings.LOGIN_MAX_FAILURES = 2
    _login(client, staff.email, "wrong")
    _login(client, staff.email, "wrong")
    assert _login(client, staff.email, PASSWORD).status_code == 429

    uid = urlsafe_base64_encode(force_bytes(staff.pk))
    url = reverse("accounts:password_reset_confirm", args=[uid, default_token_generator.make_token(staff)])
    set_url = client.get(url).url  # Django swaps the token for a session marker
    new = "another-long-password-42"
    assert client.post(set_url, {"new_password1": new, "new_password2": new}).status_code == 302
    client.logout()
    assert _login(client, staff.email, new).status_code == 302


def test_one_address_trying_many_emails_is_locked(client, staff, settings):
    settings.LOGIN_MAX_FAILURES = 2  # 6 per IP address
    for i in range(6):
        _login(client, f"guess{i}@example.com", "wrong", ip="198.51.100.9")
    assert _login(client, staff.email, PASSWORD, ip="198.51.100.9").status_code == 429
    assert _login(client, staff.email, PASSWORD, ip="198.51.100.10").status_code == 302


def test_forwarded_address_uses_the_proxy_entry(client, staff, settings):
    settings.LOGIN_MAX_FAILURES = 1  # 3 per IP address
    for i in range(3):
        client.post(
            reverse("accounts:login"),
            {"email": f"x{i}@example.com", "password": "wrong"},
            HTTP_X_FORWARDED_FOR=f"10.0.0.{i}, 198.51.100.7",  # first part is forged, last is from Caddy
        )
    response = client.post(
        reverse("accounts:login"), {"email": staff.email, "password": PASSWORD}, HTTP_X_FORWARDED_FOR="1.2.3.4, 198.51.100.7"
    )
    assert response.status_code == 429


# --------------------------------------------------------------------------- Alerts


def test_failed_background_job_emails_admins():
    class FakeTask:
        name = "apps.core.tasks.send_email"

    email_admins_on_failure(sender=FakeTask(), task_id="abc", exception=RuntimeError("SMTP down"))
    assert len(mail.outbox) == 1
    assert mail.outbox[0].to == ["ops@example.com"]
    assert "send_email" in mail.outbox[0].subject and "SMTP down" in mail.outbox[0].body


def test_backup_check(settings, tmp_path):
    settings.BACKUP_DIR = ""
    assert check_backups() == "skipped"

    settings.BACKUP_DIR = str(tmp_path)
    assert check_backups() == "stale"
    assert "no backups at all" in mail.outbox[-1].body

    old = tmp_path / "db-20261201-0200.dump"
    old.write_bytes(b"x")
    two_days_ago = time.time() - 48 * 3600
    os.utime(old, (two_days_ago, two_days_ago))
    assert check_backups() == "stale"
    assert "48 hours old" in mail.outbox[-1].body

    (tmp_path / "db-20261211-0200.dump").write_bytes(b"x")
    sent = len(mail.outbox)
    assert check_backups().startswith("ok")
    assert len(mail.outbox) == sent


# --------------------------------------------------------------------------- Importer


@pytest.fixture
def csv_file(tmp_path):
    def write(text):
        path = tmp_path / "tasks.csv"
        path.write_text(text.strip() + "\n", encoding="utf-8")
        return str(path)

    return write


def _run(*args):
    out, err = io.StringIO(), io.StringIO()
    call_command("import_tasks", *args, stdout=out, stderr=err)
    return out.getvalue(), err.getvalue()


def test_import_dry_run_writes_nothing(csv_file, admin, project, staff):
    path = csv_file("Title,Status\nFirst,To do\nSecond,Done\n")
    out, _ = _run(path, "--project", "LCE", "--dry-run")
    assert "2 task(s) are ready" in out
    assert "1 Done task(s) have no Completed date" in out
    assert not Task.objects.exists()


def test_import_creates_tasks_quietly(csv_file, admin, project, staff):
    AutomationRule.objects.create(
        name="Everything", trigger_type=Trigger.TASK_CREATED, conditions=[],
        actions=[{"type": "send_email", "params": {"to": "assignee", "subject": "x", "body": "y"}}], is_active=True,
    )
    path = csv_file(
        """
Task,Assignee,Priority,Due date,Estimate,Labels,Status,Notes,External link
Beam table,staff@example.com,High,31/12/2026,4h,"bug, backend",doing,From the sheet,https://github.com/o/r/issues/4
Slab check,@staff,,2026-12-20,,backend,,,
,,,,,,,,
Old work,Staff,low,,,,complete,,
"""
    )
    out, _ = _run(path, "--project", "lce")
    assert "Imported 3 task(s) (3 into LCE): LCE-1 to LCE-3" in out

    beam = Task.objects.get(title="Beam table")
    assert (beam.assignee, beam.priority, beam.status) == (staff, "high", "in_progress")
    assert beam.due_date == datetime.date(2026, 12, 31)
    assert float(beam.estimate_hours) == 4.0
    assert sorted(beam.labels.values_list("name", flat=True)) == ["backend", "bug"]
    assert beam.description == "From the sheet" and beam.external_ref.endswith("/issues/4")
    assert beam.reporter == admin
    assert Task.objects.get(title="Old work").status == "done"
    assert Label.objects.filter(name="backend").count() == 1

    # Quiet: nobody is notified and no automation runs, but the history is still written.
    assert not Notification.objects.exists()
    assert not mail.outbox
    assert not AutomationRun.objects.exists()
    created = Event.objects.filter(type=EventType.TASK_CREATED)
    assert created.count() == 3 and all(e.payload.get("imported") for e in created)


def test_import_rejects_the_whole_file_on_any_problem(csv_file, admin, project, other_staff):
    path = csv_file(
        "Title,Status,Priority,Assignee,Due date\n"
        "Good row,To do,High,,\n"
        "Bad status,Sleeping,,,\n"
        "Bad person,,,other@example.com,\n"
        "Bad date,,Extreme,,someday\n"
    )
    with pytest.raises(CommandError, match="4 problem"):
        _, err = _run(path, "--project", "LCE")
    assert not Task.objects.exists()


def test_import_explains_problems(csv_file, admin, project, other_staff):
    path = csv_file("Title,Assignee\nBad person,other@example.com\n")
    err = io.StringIO()
    with pytest.raises(CommandError):
        call_command("import_tasks", path, "--project", "LCE", stdout=io.StringIO(), stderr=err)
    assert "Row 2: 'other@example.com' isn't an active user who can see LCE" in err.getvalue()


def test_import_needs_a_project(csv_file, admin, project):
    with pytest.raises(CommandError, match="--project"):
        _run(csv_file("Title\nOne\n"))
    with pytest.raises(CommandError, match="No project called NOPE"):
        _run(csv_file("Title\nOne\n"), "--project", "NOPE")
    Project.objects.filter(pk=project.pk).update(status=Project.Status.ARCHIVED)
    with pytest.raises(CommandError):
        _run(csv_file("Title\nOne\n"), "--project", "LCE")


def test_import_round_trips_the_csv_export(client_for, csv_file, manager, admin, staff, project, prepj_project):
    t = services.create_task(manager, project=project, title="Exported", assignee=staff, priority="urgent")
    services.update_task(manager, t, status=Task.Status.DONE)
    two_weeks_ago = timezone.now() - datetime.timedelta(days=14)
    Task.objects.filter(pk=t.pk).update(created_at=two_weeks_ago - datetime.timedelta(days=3), completed_at=two_weeks_ago)
    exported = client_for(manager).get(reverse("reports:tasks_csv") + "?project=LCE").content.decode("utf-8-sig")

    # Staff can't see PREP J, so the copy goes to the manager instead.
    path = csv_file(exported.replace("Staff", "Manager"))
    out, _ = _run(path, "--project", "QB")
    assert "1 into QB" in out
    copy = Task.objects.get(project=prepj_project)
    assert (copy.title, copy.priority, copy.status, copy.assignee) == ("Exported", "urgent", "done", manager)
    assert abs((copy.completed_at - two_weeks_ago).total_seconds()) < 60  # history kept, not "today"
    assert copy.created_at < copy.completed_at


def test_import_with_notify_tells_assignees(csv_file, admin, project, staff):
    _run(csv_file("Title,Assignee\nPing me,staff@example.com\n"), "--project", "LCE", "--notify")
    assert Notification.objects.filter(recipient=staff).count() == 1
