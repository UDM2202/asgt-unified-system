"""Who can see and change projects and tasks.

Admin/Manager: everything. Staff: projects in their products; they can create tasks there,
edit tasks they're assigned to or reported, and comment on any task they can see.
"""

from apps.accounts.permissions import is_manager, visible_product_ids

from .models import Project, Task


def visible_projects(user):
    qs = Project.objects.select_related("product", "owner")
    return qs if is_manager(user) else qs.filter(product__in=visible_product_ids(user))


def visible_tasks(user):
    qs = Task.objects.select_related("project__product", "assignee", "reporter", "parent__project")
    return qs if is_manager(user) else qs.filter(project__product__in=visible_product_ids(user))


def can_view_project(user, project):
    return is_manager(user) or project.product_id in visible_product_ids(user)


def can_manage_projects(user):
    return is_manager(user)


def can_create_task(user, project):
    return can_view_project(user, project) and project.status != Project.Status.ARCHIVED


def can_view_task(user, task):
    return can_view_project(user, task.project)


def can_edit_task(user, task):
    if is_manager(user):
        return True
    return can_view_task(user, task) and user.pk in (task.assignee_id, task.reporter_id)


def can_delete_task(user, task):
    return is_manager(user) or (can_view_task(user, task) and task.reporter_id == user.pk)


def can_edit_comment(user, comment):
    return comment.author_id == user.pk


def can_delete_comment(user, comment):
    return comment.author_id == user.pk or is_manager(user)


def can_delete_attachment(user, attachment):
    return attachment.uploaded_by_id == user.pk or is_manager(user)
