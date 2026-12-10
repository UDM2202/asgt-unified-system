import os

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models
from django.urls import reverse
from django.utils import timezone

from apps.core.models import UUIDModel

key_validator = RegexValidator(
    r"^[A-Z][A-Z0-9]{1,5}$", "Use 2 to 6 capital letters or digits, starting with a letter (for example SDH or PJ2)."
)


class Project(UUIDModel):
    class Status(models.TextChoices):
        PLANNED = "planned", "Planned"
        ACTIVE = "active", "Active"
        ON_HOLD = "on_hold", "On hold"
        COMPLETED = "completed", "Completed"
        ARCHIVED = "archived", "Archived"

    name = models.CharField(max_length=120)
    key = models.CharField(
        max_length=6,
        unique=True,
        validators=[key_validator],
        help_text="Short code used in task IDs, like SDH-42. Can't be changed later.",
    )
    product = models.ForeignKey("products.Product", on_delete=models.PROTECT, related_name="projects")
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="owned_projects"
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)
    description = models.TextField(blank=True)
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    task_counter = models.PositiveIntegerField(default=0, editable=False)

    class Meta:
        ordering = ["name"]
        indexes = [models.Index(fields=["product", "status"])]

    def __str__(self):
        return f"{self.key} {self.name}"

    def clean(self):
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValidationError({"end_date": "The end date can't be before the start date."})

    def get_absolute_url(self):
        return reverse("tasks:project_board", args=[self.key])


class Label(UUIDModel):
    name = models.CharField(max_length=40, unique=True)
    color = models.CharField(max_length=7, default="#5B6875")

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Task(UUIDModel):
    class Status(models.TextChoices):
        BACKLOG = "backlog", "Backlog"
        TODO = "todo", "To do"
        IN_PROGRESS = "in_progress", "In progress"
        IN_REVIEW = "in_review", "In review"
        DONE = "done", "Done"

    class Priority(models.TextChoices):
        LOW = "low", "Low"
        MEDIUM = "medium", "Medium"
        HIGH = "high", "High"
        URGENT = "urgent", "Urgent"

    PRIORITY_RANK = {"urgent": 0, "high": 1, "medium": 2, "low": 3}

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="tasks")
    number = models.PositiveIntegerField(editable=False)
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.CASCADE, related_name="subtasks", verbose_name="Parent task"
    )
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="assigned_tasks"
    )
    reporter = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="reported_tasks"
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.TODO)
    priority = models.CharField(max_length=10, choices=Priority.choices, default=Priority.MEDIUM)
    due_date = models.DateField(null=True, blank=True)
    estimate_hours = models.DecimalField(
        "Estimate (hours)", max_digits=5, decimal_places=1, null=True, blank=True
    )
    labels = models.ManyToManyField(Label, blank=True, related_name="tasks")
    external_ref = models.CharField(
        "External link", max_length=255, blank=True, help_text="A GitHub issue or PR URL, for example."
    )
    position = models.FloatField(default=0)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["position", "created_at"]
        constraints = [models.UniqueConstraint(fields=["project", "number"], name="unique_task_number_per_project")]
        indexes = [
            models.Index(fields=["status"]),
            models.Index(fields=["assignee", "status"]),
            models.Index(fields=["due_date"]),
            models.Index(fields=["project", "status", "position"]),
        ]

    def __str__(self):
        return f"{self.key} {self.title}"

    @property
    def key(self):
        return f"{self.project.key}-{self.number}"

    def get_absolute_url(self):
        return reverse("tasks:task_detail", args=[self.key])

    @property
    def is_done(self):
        return self.status == self.Status.DONE

    @property
    def is_overdue(self):
        return bool(self.due_date and not self.is_done and self.due_date < timezone.localdate())

    def clean(self):
        if self.parent_id:
            if self.parent_id == self.pk:
                raise ValidationError({"parent": "A task can't be its own parent."})
            if self.parent.parent_id:
                raise ValidationError({"parent": "Subtasks can't have their own subtasks."})
            if self.project_id and self.parent.project_id != self.project_id:
                raise ValidationError({"parent": "A subtask must be in the same project as its parent."})


class Comment(UUIDModel):
    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="comments")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    body = models.TextField()

    class Meta:
        ordering = ["created_at"]

    def __str__(self):
        return f"Comment on {self.task_id}"

    @property
    def was_edited(self):
        return (self.updated_at - self.created_at).total_seconds() > 2


def attachment_path(instance, filename):
    return f"attachments/{instance.task_id}/{instance.id}/{os.path.basename(filename)}"


class Attachment(UUIDModel):
    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="attachments")
    file = models.FileField(upload_to=attachment_path, max_length=255)
    name = models.CharField(max_length=255)
    size = models.PositiveBigIntegerField(default=0)
    content_type = models.CharField(max_length=120, blank=True)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["created_at"]

    def __str__(self):
        return self.name
