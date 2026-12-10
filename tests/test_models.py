import pytest
from django.core.exceptions import ValidationError

from apps.accounts.models import User
from apps.core import audit
from apps.core.models import AuditLog
from apps.events.models import AppendOnlyError, Event, EventType
from apps.events.services import emit
from apps.tasks import services
from apps.tasks.models import Project, Task


def test_products_are_seeded_by_migration(db):
    from apps.products.models import Product

    assert set(Product.objects.values_list("slug", flat=True)) >= {"sdh", "prep-j", "internal"}
    assert Product.objects.get(slug="sdh").full_name == "Sphere Design Hub"


def test_user_email_is_lowercased_and_handle_unique(db):
    a = User.objects.create_user("Jo.Smith@Example.com", "x" * 12, full_name="Jo Smith")
    b = User.objects.create_user("jo.smith@other.com", "x" * 12, full_name="Jo Smith")
    assert a.email == "jo.smith@example.com"
    assert a.handle == "jo.smith"
    assert b.handle == "jo.smith2"


def test_user_without_password_is_invited(db):
    user = User.objects.create_user("new@example.com", full_name="New Person")
    assert user.is_invited
    assert not user.is_pending


def test_task_numbers_are_sequential_per_project(project, manager, sdh):
    t1 = services.create_task(manager, project=project, title="One")
    t2 = services.create_task(manager, project=project, title="Two")
    other = Project.objects.create(name="Other", key="OTH", product=sdh)
    t3 = services.create_task(manager, project=other, title="Three")
    assert (t1.key, t2.key, t3.key) == ("LCE-1", "LCE-2", "OTH-1")


def test_project_key_must_be_short_capitals(sdh):
    with pytest.raises(ValidationError):
        Project(name="Bad", key="bad-key", product=sdh).full_clean()


def test_project_end_before_start_is_invalid(sdh):
    import datetime

    p = Project(name="X", key="XX", product=sdh, start_date=datetime.date(2026, 5, 1), end_date=datetime.date(2026, 4, 1))
    with pytest.raises(ValidationError):
        p.full_clean()


def test_subtasks_are_one_level_deep(task, manager):
    sub = services.create_task(manager, project=task.project, parent=task, title="Sub")
    with pytest.raises(ValidationError):
        services.create_task(manager, project=task.project, parent=sub, title="Sub-sub")


def test_subtask_must_share_project(task, manager, prepj_project):
    with pytest.raises(ValidationError):
        services.create_task(manager, project=prepj_project, parent=task, title="Wrong project")


def test_overdue_flag(task):
    import datetime

    from django.utils import timezone

    task.due_date = timezone.localdate() - datetime.timedelta(days=1)
    assert task.is_overdue
    task.status = Task.Status.DONE
    assert not task.is_overdue


def test_events_are_append_only(db):
    event = emit("test.happened", value=1)
    event.payload = {"value": 2}
    with pytest.raises(AppendOnlyError):
        event.save()
    with pytest.raises(AppendOnlyError):
        event.delete()


def test_creating_a_task_writes_event_and_audit(task, manager):
    created = Event.objects.get(type=EventType.TASK_CREATED)
    assert created.actor == manager
    assert created.payload["key"] == "LCE-1"
    assert created.product == task.project.product
    assert Event.objects.filter(type=EventType.TASK_ASSIGNED).count() == 1
    log = AuditLog.objects.get(action="create", object_type="tasks.task")
    assert log.after["title"] == "Check deflection"


def test_status_change_records_diff_and_completion(task, manager):
    services.update_task(manager, task, status=Task.Status.DONE)
    task.refresh_from_db()
    assert task.completed_at is not None
    change = Event.objects.get(type=EventType.TASK_STATUS_CHANGED)
    assert change.payload["from_status"] == "todo"
    assert change.payload["to_status"] == "done"
    log = AuditLog.objects.filter(action="update").get()
    assert log.before["status"] == "todo" and log.after["status"] == "done"


def test_no_op_update_writes_nothing(task, manager):
    before = Event.objects.count()
    _, changed = services.update_task(manager, task, title=task.title)
    assert changed == set()
    assert Event.objects.count() == before


def test_snapshot_handles_m2m_and_fk(task):
    snap = audit.snapshot(task, ["assignee", "labels", "due_date"])
    assert snap == {"assignee": str(task.assignee_id), "labels": [], "due_date": None}
