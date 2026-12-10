from django.contrib import admin

from .models import Attachment, Comment, Label, Project, Task


@admin.register(Project)
class ProjectAdmin(admin.ModelAdmin):
    list_display = ["key", "name", "product", "status", "owner"]
    list_filter = ["product", "status"]
    search_fields = ["key", "name"]


@admin.register(Task)
class TaskAdmin(admin.ModelAdmin):
    list_display = ["__str__", "status", "priority", "assignee", "due_date"]
    list_filter = ["status", "priority", "project__product"]
    search_fields = ["title"]
    raw_id_fields = ["parent", "project"]


admin.site.register(Label)
admin.site.register(Comment)
admin.site.register(Attachment)
