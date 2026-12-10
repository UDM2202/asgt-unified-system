import pytest

from apps.accounts.models import Role
from apps.accounts.permissions import can_assign_role, can_edit_user, is_admin, is_manager
from apps.tasks import services
from apps.tasks.permissions import (
    can_delete_task,
    can_edit_task,
    can_view_task,
    visible_projects,
    visible_tasks,
)


def test_role_helpers(admin, manager, staff):
    assert is_admin(admin) and is_manager(admin)
    assert is_manager(manager) and not is_admin(manager)
    assert not is_manager(staff)


def test_staff_only_see_their_products(staff, project, prepj_project, manager):
    services.create_task(manager, project=prepj_project, title="Hidden")
    services.create_task(manager, project=project, title="Visible")
    assert list(visible_projects(staff)) == [project]
    assert [t.title for t in visible_tasks(staff)] == ["Visible"]


def test_manager_sees_everything(manager, project, prepj_project):
    assert set(visible_projects(manager)) == {project, prepj_project}


def test_staff_edit_only_own_tasks(staff, manager, project, task):
    assert can_edit_task(staff, task)  # assignee
    unassigned = services.create_task(manager, project=project, title="Someone else's")
    assert can_view_task(staff, unassigned)
    assert not can_edit_task(staff, unassigned)
    assert can_edit_task(manager, unassigned)


def test_staff_can_delete_only_tasks_they_reported(staff, manager, project, task):
    assert not can_delete_task(staff, task)
    mine = services.create_task(staff, project=project, title="Mine")
    assert can_delete_task(staff, mine)


def test_role_assignment_limits(admin, manager):
    assert can_assign_role(admin, Role.ADMIN)
    assert can_assign_role(manager, Role.STAFF)
    assert not can_assign_role(manager, Role.MANAGER)
    assert not can_assign_role(manager, Role.ADMIN)


def test_managers_cannot_edit_admins(admin, manager, staff):
    assert can_edit_user(manager, staff)
    assert not can_edit_user(manager, admin)
    assert can_edit_user(admin, manager)


@pytest.mark.parametrize("url_name", ["accounts:team", "accounts:invite", "tasks:project_create", "tasks:label_list"])
def test_staff_blocked_from_manager_pages(client_for, staff, url_name):
    from django.urls import reverse

    assert client_for(staff).get(reverse(url_name)).status_code == 403


def test_staff_get_404_for_other_products(client_for, other_staff, task, project):
    c = client_for(other_staff)
    assert c.get(task.get_absolute_url()).status_code == 404
    assert c.get(project.get_absolute_url()).status_code == 404


def test_anonymous_redirected_to_login(client, task):
    response = client.get(task.get_absolute_url())
    assert response.status_code == 302
    assert "/accounts/login/" in response["Location"]
