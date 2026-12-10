import uuid

from django.conf import settings
from django.db import models

from apps.core.models import UUIDModel
from apps.events.models import EventType


class Trigger(models.TextChoices):
    TASK_CREATED = EventType.TASK_CREATED, "Task created"
    TASK_STATUS_CHANGED = EventType.TASK_STATUS_CHANGED, "Task status changed"
    TASK_OVERDUE = EventType.TASK_OVERDUE, "Task becomes overdue"
    GITHUB_ISSUE_OPENED = EventType.GITHUB_ISSUE_OPENED, "GitHub issue opened"
    GITHUB_PR_MERGED = EventType.GITHUB_PR_MERGED, "GitHub pull request merged"


class AutomationRule(UUIDModel):
    """When `trigger_type` happens and every condition matches, run the actions in order.

    conditions: [{"field": "task.priority", "op": "equals", "value": "urgent"}, ...]
    actions:    [{"type": "send_slack", "params": {"channel": "#dev", "message": "..."}}, ...]
    """

    name = models.CharField(max_length=120)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    trigger_type = models.CharField(max_length=40, choices=Trigger.choices)
    conditions = models.JSONField(default=list, blank=True)
    actions = models.JSONField(default=list)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["name"]
        indexes = [models.Index(fields=["trigger_type", "is_active"])]

    def __str__(self):
        return self.name


class AutomationRun(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Queued"
        RUNNING = "running", "Running"
        RETRYING = "retrying", "Retrying"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"
        SKIPPED = "skipped", "Conditions not met"

    FINISHED = {Status.SUCCEEDED, Status.FAILED, Status.SKIPPED}

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    rule = models.ForeignKey(AutomationRule, on_delete=models.CASCADE, related_name="runs")
    event = models.ForeignKey("events.Event", on_delete=models.PROTECT, related_name="automation_runs")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    # The rule's actions as they were when the run started, so edits don't change a run mid-retry.
    actions = models.JSONField(default=list)
    # {"conditions": [...each with matched true/false...], "actions": [{"status": "ok", "output": ...}, ...]}
    result = models.JSONField(default=dict, blank=True)
    error = models.TextField(blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [models.UniqueConstraint(fields=["rule", "event"], name="one_run_per_rule_and_event")]
        indexes = [models.Index(fields=["rule", "-created_at"]), models.Index(fields=["status", "-created_at"])]

    def __str__(self):
        return f"{self.rule} on {self.event_id}: {self.status}"

    @property
    def duration(self):
        if self.started_at and self.finished_at:
            return self.finished_at - self.started_at
        return None
