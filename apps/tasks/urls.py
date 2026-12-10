from django.urls import path

from . import views

app_name = "tasks"
urlpatterns = [
    path("", views.my_work, name="my_work"),
    path("tasks/", views.task_list, name="task_list"),
    path("tasks/new/", views.task_create, name="task_create"),
    path("tasks/<str:key>/", views.task_detail, name="task_detail"),
    path("tasks/<str:key>/edit/<str:field>/", views.task_update_field, name="task_update_field"),
    path("tasks/<str:key>/move/", views.task_move, name="task_move"),
    path("tasks/<str:key>/delete/", views.task_delete, name="task_delete"),
    path("tasks/<str:key>/comments/", views.comment_create, name="comment_create"),
    path("tasks/<str:key>/attachments/", views.attachment_upload, name="attachment_upload"),
    path("comments/<uuid:pk>/edit/", views.comment_edit, name="comment_edit"),
    path("comments/<uuid:pk>/delete/", views.comment_delete, name="comment_delete"),
    path("files/<uuid:pk>/", views.attachment_download, name="attachment_download"),
    path("files/<uuid:pk>/delete/", views.attachment_delete, name="attachment_delete"),
    path("projects/", views.project_list, name="project_list"),
    path("projects/new/", views.project_create, name="project_create"),
    path("projects/<str:key>/", views.project_board, name="project_board"),
    path("projects/<str:key>/list/", views.project_tasks, name="project_tasks"),
    path("projects/<str:key>/edit/", views.project_edit, name="project_edit"),
    path("labels/", views.label_list, name="label_list"),
    path("labels/<uuid:pk>/delete/", views.label_delete, name="label_delete"),
]
