import logging

from celery import shared_task
from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.events.models import Event, EventType
from apps.events.services import current_automation_run, emit
from apps.integrations.clients import TransientError
from apps.tasks.models import Task
from apps.tasks.services import task_payload

from .actions import RUNNERS
from .engine import build_context, evaluate
from .models import AutomationRule, AutomationRun, Trigger

log = logging.getLogger(__name__)


def backoff(retries):
    """30s, 1m, 2m, 4m, 8m ... capped at 30 minutes."""
    return min(30 * 2**retries, 1800)


@shared_task
def dispatch_event(event_id):
    """Match an event against active rules. Every match (or miss) is logged as a run."""
    event = Event.objects.select_related("product", "actor").filter(pk=event_id).first()
    if event is None or event.payload.get("via_automation"):
        return
    rules = AutomationRule.objects.filter(is_active=True, trigger_type=event.type)
    if not rules:
        return
    ctx = build_context(event)
    for rule in rules:
        matched, details = evaluate(rule.conditions, ctx)
        try:
            with transaction.atomic():
                run = AutomationRun.objects.create(
                    rule=rule,
                    event=event,
                    actions=rule.actions,
                    status=AutomationRun.Status.PENDING if matched else AutomationRun.Status.SKIPPED,
                    result={"conditions": details, "actions": []},
                    finished_at=None if matched else timezone.now(),
                )
        except IntegrityError:
            continue  # already handled this rule for this event
        if matched:
            transaction.on_commit(lambda run_id=str(run.pk): execute_run.delay(run_id))


@shared_task(bind=True, max_retries=None)
def execute_run(self, run_id):
    run = AutomationRun.objects.select_related("rule", "event__product").filter(pk=run_id).first()
    if run is None or run.status in AutomationRun.FINISHED:
        return
    run.status = AutomationRun.Status.RUNNING
    run.attempts += 1
    run.started_at = run.started_at or timezone.now()
    run.save(update_fields=["status", "attempts", "started_at"])

    ctx = build_context(run.event)
    results = list(run.result.get("actions") or [])
    token = current_automation_run.set(str(run.pk))
    try:
        for index, action in enumerate(run.actions):
            while len(results) <= index:
                results.append({"type": action.get("type"), "status": "pending"})
            if results[index]["status"] == "ok":
                continue  # done on an earlier attempt; don't send twice
            runner = RUNNERS[action["type"]]
            try:
                with transaction.atomic():
                    output = runner(action.get("params") or {}, ctx)
                results[index] = {"type": action["type"], "status": "ok", "output": output}
            except TransientError as exc:
                results[index] = {"type": action["type"], "status": "error", "error": str(exc)}
                _save(run, results, error=str(exc))
                if run.attempts > settings.AUTOMATION_MAX_RETRIES:
                    return _finish(run, results, AutomationRun.Status.FAILED, f"Gave up after {run.attempts} attempts: {exc}")
                run.status = AutomationRun.Status.RETRYING
                run.save(update_fields=["status"])
                raise self.retry(exc=exc, countdown=backoff(run.attempts - 1))
            except Exception as exc:  # permanent: bad config, missing project, template error ...
                log.exception("Automation %s action %s failed", run.rule_id, action["type"])
                results[index] = {"type": action["type"], "status": "error", "error": str(exc)}
                return _finish(run, results, AutomationRun.Status.FAILED, str(exc))
            # Later actions see changes made by earlier ones (e.g. a created task).
            ctx = build_context(run.event) | {"previous": results[index].get("output")}
    finally:
        current_automation_run.reset(token)
    _finish(run, results, AutomationRun.Status.SUCCEEDED, "")


def _save(run, results, error=""):
    run.result = {**run.result, "actions": results}
    run.error = error
    run.save(update_fields=["result", "error"])


def _finish(run, results, status, error):
    run.result = {**run.result, "actions": results}
    run.status = status
    run.error = error
    run.finished_at = timezone.now()
    run.save(update_fields=["result", "status", "error", "finished_at"])


@shared_task
def check_overdue_tasks():
    """Every 15 minutes (Celery beat): emit task.overdue once per task per due date."""
    if not AutomationRule.objects.filter(is_active=True, trigger_type=Trigger.TASK_OVERDUE).exists():
        return 0
    today = timezone.localdate()
    count = 0
    late = Task.objects.filter(due_date__lt=today).exclude(status=Task.Status.DONE).select_related("project__product")
    for task in late:
        due = task.due_date.isoformat()
        seen = Event.objects.filter(type=EventType.TASK_OVERDUE, payload__task_id=str(task.pk), payload__due_date=due)
        if seen.exists():
            continue
        emit(
            EventType.TASK_OVERDUE,
            product=task.project.product,
            **task_payload(task, due_date=due, days_overdue=(today - task.due_date).days),
        )
        count += 1
    return count


@shared_task
def retry_run(run_id):
    """Manual retry from the run history page: start again, skipping actions that already worked."""
    run = AutomationRun.objects.filter(pk=run_id).first()
    if run and run.status == AutomationRun.Status.FAILED:
        run.status = AutomationRun.Status.PENDING
        run.attempts = 0
        run.finished_at = None
        run.save(update_fields=["status", "attempts", "finished_at"])
        execute_run.delay(str(run.pk))
