import datetime

from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from apps.core.models import Notification
from apps.events.models import Event, EventType
from apps.tasks import services
from apps.tasks.models import Attachment, Comment, Label, Task


def test_my_work_groups_tasks(client_for, staff, task):
    task.due_date = timezone.localdate() - datetime.timedelta(days=2)
    task.save()
    html = client_for(staff).get(reverse("tasks:my_work")).content.decode()
    assert "Overdue" in html and "Check deflection" in html


def test_create_task_from_modal(client_for, staff, project, htmx):
    c = client_for(staff)
    assert c.get(reverse("tasks:task_create") + "?project=LCE", **htmx).status_code == 200
    response = c.post(
        reverse("tasks:task_create"),
        {"title": "New thing", "project": project.pk, "status": "todo", "priority": "high", "assignee": staff.pk},
        **htmx,
    )
    assert response.status_code == 204
    task = Task.objects.get(title="New thing")
    assert response["HX-Redirect"] == task.get_absolute_url()
    assert task.reporter == staff
    assert Event.objects.filter(type=EventType.TASK_CREATED, payload__task_id=str(task.pk)).exists()


def test_staff_cannot_create_task_in_other_product(client_for, staff, prepj_project, htmx):
    response = client_for(staff).post(
        reverse("tasks:task_create"),
        {"title": "Sneaky", "project": prepj_project.pk, "status": "todo", "priority": "low"},
        **htmx,
    )
    assert response.status_code == 200  # re-rendered form with an error
    assert not Task.objects.filter(title="Sneaky").exists()


def test_cannot_assign_someone_without_access(client_for, manager, project, other_staff, htmx):
    response = client_for(manager).post(
        reverse("tasks:task_create"),
        {"title": "X", "project": project.pk, "status": "todo", "priority": "low", "assignee": other_staff.pk},
        **htmx,
    )
    assert response.status_code == 200
    assert not Task.objects.filter(title="X").exists()


def test_task_detail_renders(client_for, staff, task):
    html = client_for(staff).get(task.get_absolute_url()).content.decode()
    assert "LCE-1" in html and "Check deflection" in html and "created the task" in html


def test_inline_status_update(client_for, staff, task, htmx):
    c = client_for(staff)
    response = c.post(reverse("tasks:task_update_field", args=[task.key, "status"]), {"status": "in_review"}, **htmx)
    assert response.status_code == 200
    assert "task-panel" in response.content.decode()
    task.refresh_from_db()
    assert task.status == "in_review"
    assert Event.objects.filter(type=EventType.TASK_STATUS_CHANGED).count() == 1


def test_inline_update_rejects_bad_value(client_for, staff, task, htmx):
    response = client_for(staff).post(
        reverse("tasks:task_update_field", args=[task.key, "priority"]), {"priority": "whenever"}, **htmx
    )
    assert response.status_code == 422


def test_inline_update_unknown_field_404(client_for, manager, task, htmx):
    response = client_for(manager).post(reverse("tasks:task_update_field", args=[task.key, "reporter"]), {}, **htmx)
    assert response.status_code == 404


def test_inline_labels_update(client_for, manager, task, htmx):
    bug = Label.objects.create(name="bug")
    client_for(manager).post(reverse("tasks:task_update_field", args=[task.key, "labels"]), {"labels": [bug.pk]}, **htmx)
    assert list(task.labels.all()) == [bug]


def test_staff_cannot_edit_others_task(client_for, staff, manager, project, htmx):
    other = services.create_task(manager, project=project, title="Not yours")
    response = client_for(staff).post(
        reverse("tasks:task_update_field", args=[other.key, "status"]), {"status": "done"}, **htmx
    )
    assert response.status_code == 403


def test_board_move_changes_status_and_order(client_for, manager, project, htmx):
    a = services.create_task(manager, project=project, title="A", status="in_progress")
    b = services.create_task(manager, project=project, title="B", status="todo")
    c = client_for(manager)
    response = c.post(
        reverse("tasks:task_move", args=[b.key]), {"status": "in_progress", "order": f"{b.pk},{a.pk}"}, **htmx
    )
    assert response.status_code == 204
    a.refresh_from_db()
    b.refresh_from_db()
    assert b.status == "in_progress"
    assert b.position < a.position
    assert "moved to In progress" in response["HX-Trigger"]


def test_board_renders_columns(client_for, staff, task):
    html = client_for(staff).get(reverse("tasks:project_board", args=["LCE"])).content.decode()
    for label in ["Backlog", "To do", "In progress", "In review", "Done"]:
        assert label in html
    assert 'data-task-id="%s"' % task.pk in html


def test_task_list_filters(client_for, manager, project, staff, htmx):
    services.create_task(manager, project=project, title="Urgent bug", priority="urgent", assignee=staff)
    services.create_task(manager, project=project, title="Low chore", priority="low")
    c = client_for(manager)
    html = c.get(reverse("tasks:task_list"), {"priority": "urgent"}).content.decode()
    assert "Urgent bug" in html and "Low chore" not in html
    html = c.get(reverse("tasks:task_list"), {"assignee": "none"}).content.decode()
    assert "Low chore" in html and "Urgent bug" not in html
    html = c.get(reverse("tasks:task_list"), {"q": "LCE-2"}).content.decode()
    assert "Low chore" in html and "Urgent bug" not in html
    # htmx requests targeting the results get only the table partial
    partial = c.get(reverse("tasks:task_list"), {"product": "sdh"}, HTTP_HX_TARGET="task-results", **htmx)
    assert b"<html" not in partial.content and b"task-results" in partial.content


def test_task_list_overdue_filter(client_for, manager, project):
    late = services.create_task(manager, project=project, title="Late", due_date=timezone.localdate() - datetime.timedelta(days=1))
    services.create_task(manager, project=project, title="Fine", due_date=timezone.localdate() + datetime.timedelta(days=3))
    html = client_for(manager).get(reverse("tasks:task_list"), {"due": "overdue"}).content.decode()
    assert late.title in html and "Fine" not in html


def test_comment_with_mention_notifies_and_emails(client_for, staff, manager, task, htmx):
    c = client_for(manager)
    response = c.post(reverse("tasks:comment_create", args=[task.key]), {"body": f"Ping @{staff.handle} please"}, **htmx)
    assert response.status_code == 200
    assert 'class="mention"' in response.content.decode()
    note = Notification.objects.get(recipient=staff, kind="mention")
    assert task.key in note.text
    assert any(staff.email in m.to for m in mail.outbox)
    assert Event.objects.filter(type=EventType.COMMENT_ADDED).exists()


def test_mentions_of_people_without_access_are_ignored(client_for, manager, task, other_staff, htmx):
    client_for(manager).post(reverse("tasks:comment_create", args=[task.key]), {"body": f"@{other_staff.handle}"}, **htmx)
    assert not Notification.objects.filter(recipient=other_staff).exists()


def test_empty_comment_rejected(client_for, staff, task, htmx):
    response = client_for(staff).post(reverse("tasks:comment_create", args=[task.key]), {"body": "   "}, **htmx)
    assert response.status_code == 422
    assert not Comment.objects.exists()


def test_comment_edit_and_delete_permissions(client_for, staff, manager, task, htmx):
    comment = services.add_comment(staff, task, "First")
    assert client_for(manager).post(reverse("tasks:comment_edit", args=[comment.pk]), {"body": "Hijack"}, **htmx).status_code == 403
    c = client_for(staff)
    c.post(reverse("tasks:comment_edit", args=[comment.pk]), {"body": "Edited"}, **htmx)
    comment.refresh_from_db()
    assert comment.body == "Edited"
    c.post(reverse("tasks:comment_delete", args=[comment.pk]), **htmx)
    assert not Comment.objects.exists()


def test_attachment_upload_download_delete(client_for, staff, other_staff, task, htmx, settings):
    c = client_for(staff)
    upload = SimpleUploadedFile("calc.txt", b"M = wL^2/8", content_type="text/plain")
    response = c.post(reverse("tasks:attachment_upload", args=[task.key]), {"files": [upload]}, **htmx)
    assert response.status_code == 200
    attachment = Attachment.objects.get()
    assert attachment.size == 10

    download = c.get(reverse("tasks:attachment_download", args=[attachment.pk]))
    assert b"".join(download.streaming_content) == b"M = wL^2/8"
    c.logout()
    assert client_for(other_staff).get(reverse("tasks:attachment_download", args=[attachment.pk])).status_code == 403

    client_for(staff).post(reverse("tasks:attachment_delete", args=[attachment.pk]), **htmx)
    assert not Attachment.objects.exists()


def test_attachment_size_limit(client_for, staff, task, htmx, settings):
    settings.MAX_UPLOAD_MB = 0
    upload = SimpleUploadedFile("big.bin", b"x" * 10)
    response = client_for(staff).post(reverse("tasks:attachment_upload", args=[task.key]), {"files": [upload]}, **htmx)
    assert "up to 0 MB" in response["HX-Trigger"]
    assert not Attachment.objects.exists()


def test_subtask_creation(client_for, manager, task, htmx):
    c = client_for(manager)
    assert c.get(reverse("tasks:task_create") + f"?parent={task.key}", **htmx).status_code == 200
    c.post(
        reverse("tasks:task_create"),
        {"title": "Sub", "project": task.project.pk, "parent": task.pk, "status": "todo", "priority": "medium"},
        **htmx,
    )
    assert task.subtasks.get().title == "Sub"


def test_delete_task(client_for, manager, task, htmx):
    response = client_for(manager).post(reverse("tasks:task_delete", args=[task.key]), **htmx)
    assert response.status_code == 204
    assert not Task.objects.exists()
    assert Event.objects.filter(type=EventType.TASK_DELETED).exists()


def test_project_create_and_edit(client_for, manager, sdh, htmx):
    c = client_for(manager)
    response = c.post(
        reverse("tasks:project_create"),
        {"name": "Slabs", "key": "slb", "product": sdh.pk, "owner": manager.pk, "status": "active"},
        **htmx,
    )
    assert response.status_code == 204
    assert response["HX-Redirect"] == "/projects/SLB/"
    response = c.post(
        reverse("tasks:project_edit", args=["SLB"]),
        {"name": "Slab design", "product": sdh.pk, "status": "on_hold"},
        **htmx,
    )
    assert response.status_code == 204
    assert Event.objects.filter(type=EventType.PROJECT_UPDATED).exists()


def test_project_list_shows_progress(client_for, staff, task):
    html = client_for(staff).get(reverse("tasks:project_list")).content.decode()
    assert "Load engine" in html and "0/1" in html


def test_notifications_panel_and_open(client_for, staff, manager, task):
    note = Notification.objects.get(recipient=staff, kind="assigned")
    c = client_for(staff)
    assert "assigned you" in c.get(reverse("core:notifications")).content.decode()
    response = c.get(reverse("core:notification_open", args=[note.pk]))
    assert response["Location"] == task.get_absolute_url()
    note.refresh_from_db()
    assert note.read_at
