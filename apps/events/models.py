import uuid

from django.conf import settings
from django.db import models


class EventType:
    """Known event types. Free-form strings are allowed so integrations can add their own."""

    TASK_CREATED = "task.created"
    TASK_UPDATED = "task.updated"
    TASK_STATUS_CHANGED = "task.status_changed"
    TASK_ASSIGNED = "task.assigned"
    TASK_DELETED = "task.deleted"
    COMMENT_ADDED = "comment.added"
    ATTACHMENT_ADDED = "attachment.added"
    PROJECT_CREATED = "project.created"
    PROJECT_UPDATED = "project.updated"
    USER_INVITED = "user.invited"
    USER_SIGNED_UP = "user.signed_up"
    USER_APPROVED = "user.approved"
    TASK_OVERDUE = "task.overdue"
    GITHUB_ISSUE_OPENED = "github.issue_opened"
    GITHUB_PR_MERGED = "github.pr_merged"
    WEBHOOK_RECEIVED = "webhook.received"


class AppendOnlyError(Exception):
    pass


class Event(models.Model):
    """Append-only log of things that happened. Feeds reporting and automation triggers."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    type = models.CharField(max_length=80)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    product = models.ForeignKey(
        "products.Product", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    payload = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["type", "-created_at"]),
            models.Index(fields=["-created_at"]),
        ]

    def __str__(self):
        return f"{self.type} @ {self.created_at:%Y-%m-%d %H:%M}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise AppendOnlyError("Events cannot be changed once written.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise AppendOnlyError("Events cannot be deleted.")
