import datetime
import json

import pytest
from django.core import mail
from django.urls import reverse
from django.utils import timezone

from apps.automations import tasks as auto_tasks
from apps.automations.engine import check, render
from apps.automations.models import AutomationRule, AutomationRun, Trigger
from apps.events.models import Event, EventType
from apps.events.services import emit
from apps.integrations import clients
from apps.integrations.models import IntegrationConfig
from apps.tasks import services
from apps.tasks.models import Task


@pytest.fixture
def slack(db, monkeypatch):
    config = IntegrationConfig(provider="slack", is_active=True)
    config.credentials = {"webhook_url": "https://hooks.slack.com/services/x"}
    config.save()
    sent = []

    class Ok:
        status_code = 200
        text = "ok"

    monkeypatch.setattr(clients.requests, "post", lambda url, **kw: sent.append(kw["json"]["text"]) or Ok())
    return sent


def rule(trigger, actions, conditions=(), **extra):
    return AutomationRule.objects.create(
        name=extra.pop("name", "Rule"), trigger_type=trigger, conditions=list(conditions), actions=actions, **extra
    )


def test_condition_operators():
    ctx = {"task": {"priority": "urgent", "labels": ["bug", "ui"], "title": "Crash on save"}, "days_overdue": 3}
    assert check({"field": "task.priority", "op": "equals", "value": "URGENT"}, ctx)
    assert check({"field": "task.priority", "op": "in", "value": "high, urgent"}, ctx)
    assert not check({"field": "task.priority", "op": "not_equals", "value": "urgent"}, ctx)
    assert check({"field": "task.labels", "op": "contains", "value": "bug"}, ctx)
    assert check({"field": "task.labels", "op": "not_contains", "value": "infra"}, ctx)
    assert check({"field": "task.title", "op": "contains", "value": "crash"}, ctx)
    assert check({"field": "days_overdue", "op": "gt", "value": "2"}, ctx)
    assert check({"field": "task.assignee", "op": "is_not_set"}, ctx)
    assert not check({"field": "task.assignee", "op": "equals", "value": "x"}, ctx)


def test_templates_render_plain_text():
    assert render("{{ task.key }} <b>{{ task.title }}</b>", {"task": {"key": "A-1", "title": "x & y"}}) == "A-1 <b>x & y</b>"


def test_task_created_rule_posts_to_slack(slack, manager, project):
    r = rule(
        Trigger.TASK_CREATED,
        [{"type": "send_slack", "params": {"message": "New urgent task {{ task.key }}: {{ task.title }}"}}],
        [{"field": "task.priority", "op": "equals", "value": "urgent"}],
    )
    services.create_task(manager, project=project, title="Server down", priority="urgent")
    services.create_task(manager, project=project, title="Typo", priority="low")
    assert slack == ["New urgent task LCE-1: Server down"]
    runs = list(r.runs.order_by("created_at"))
    assert [run.status for run in runs] == ["succeeded", "skipped"]
    assert runs[1].result["conditions"][0]["actual"] == "low"


def test_inactive_rules_do_nothing(slack, manager, project):
    rule(Trigger.TASK_CREATED, [{"type": "send_slack", "params": {"message": "hi"}}], is_active=False)
    services.create_task(manager, project=project, title="X")
    assert slack == [] and not AutomationRun.objects.exists()


def test_status_change_rule_assigns_reviewer(manager, staff, project, task):
    rule(
        Trigger.TASK_STATUS_CHANGED,
        [{"type": "assign_user", "params": {"assignee": manager.handle}}],
        [{"field": "to_status", "op": "equals", "value": "in_review"}],
    )
    services.update_task(staff, task, status="in_review")
    task.refresh_from_db()
    assert task.assignee == manager
    # The assignment made by the automation is tagged, so it can't trigger more rules.
    assigned = Event.objects.filter(type=EventType.TASK_ASSIGNED).latest("created_at")
    assert assigned.payload["via_automation"]
    assert assigned.actor is None


def test_automations_cannot_loop(manager, project):
    rule(Trigger.TASK_CREATED, [{"type": "create_task", "params": {"project": "LCE", "title": "Follow up on {{ task.key }}"}}])
    services.create_task(manager, project=project, title="Original")
    assert Task.objects.count() == 2
    assert Task.objects.filter(title="Follow up on LCE-1").exists()
    assert AutomationRun.objects.count() == 1


def test_overdue_check_emits_once_and_emails_assignee(manager, staff, project):
    services.create_task(manager, project=project, title="Late one", assignee=staff,
                         due_date=timezone.localdate() - datetime.timedelta(days=2))
    services.create_task(manager, project=project, title="Done late", status="done",
                         due_date=timezone.localdate() - datetime.timedelta(days=2))
    rule(
        Trigger.TASK_OVERDUE,
        [{"type": "send_email", "params": {"to": "assignee", "subject": "{{ task.key }} is {{ days_overdue }} days late", "body": "{{ task.url }}"}}],
    )
    mail.outbox.clear()
    assert auto_tasks.check_overdue_tasks() == 1
    assert auto_tasks.check_overdue_tasks() == 0  # same due date: no repeat
    assert [m.subject for m in mail.outbox] == ["LCE-1 is 2 days late"]
    assert mail.outbox[0].to == [staff.email]


def test_overdue_check_skips_work_when_no_rules(manager, project):
    services.create_task(manager, project=project, title="Late", due_date=timezone.localdate() - datetime.timedelta(days=1))
    assert auto_tasks.check_overdue_tasks() == 0
    assert not Event.objects.filter(type=EventType.TASK_OVERDUE).exists()


def test_github_issue_creates_task(project, sdh):
    rule(
        Trigger.GITHUB_ISSUE_OPENED,
        [{"type": "create_task", "params": {"project": "LCE", "title": "GH#{{ number }} {{ title }}", "priority": "high"}}],
        [{"field": "labels", "op": "contains", "value": "bug"}],
    )
    emit(EventType.GITHUB_ISSUE_OPENED, product=sdh, repository="asgt/sdh-web", number=9, title="Crash", labels=["bug"],
         url="https://github.com/asgt/sdh-web/issues/9", body="")
    task = Task.objects.get()
    assert task.title == "GH#9 Crash"
    assert task.external_ref == "https://github.com/asgt/sdh-web/issues/9"
    assert task.reporter is None


def test_pr_merged_moves_linked_tasks(manager, project, task, sdh):
    rule(Trigger.GITHUB_PR_MERGED, [{"type": "change_status", "params": {"status": "done"}}])
    emit(EventType.GITHUB_PR_MERGED, product=sdh, repository="r", number=1, title="Fix LCE-1 and ABC-9", body="", branch="main")
    task.refresh_from_db()
    assert task.status == "done" and task.completed_at
    run = AutomationRun.objects.get()
    assert run.result["actions"][0]["output"]["changed"] == ["LCE-1"]


def test_transient_failure_retries_without_repeating_done_actions(manager, project, monkeypatch, settings):
    settings.AUTOMATION_MAX_RETRIES = 3
    calls = {"slack": 0}

    def flaky_slack(params, ctx):
        calls["slack"] += 1
        if calls["slack"] == 1:
            raise clients.TransientError("Slack returned 503")
        return {"delivered": True}

    monkeypatch.setitem(auto_tasks.RUNNERS, "send_slack", flaky_slack)
    r = rule(
        Trigger.TASK_CREATED,
        [
            {"type": "send_email", "params": {"to": "ops@example.com", "subject": "New {{ task.key }}", "body": "x"}},
            {"type": "send_slack", "params": {"message": "hi"}},
        ],
    )
    mail.outbox.clear()
    # Queue nothing on commit; run it here. Eager apply() performs the retry inline.
    monkeypatch.setattr(auto_tasks.execute_run, "delay", lambda run_id: None)
    services.create_task(manager, project=project, title="Retry me")
    run = r.runs.get()
    auto_tasks.execute_run.apply(args=[str(run.pk)], throw=False)
    run.refresh_from_db()
    assert run.status == AutomationRun.Status.SUCCEEDED
    assert run.attempts == 2
    assert len(mail.outbox) == 1  # the email from attempt 1 wasn't sent again
    assert calls["slack"] == 2


def test_transient_failure_gives_up_after_max_retries(manager, project, monkeypatch, settings):
    settings.AUTOMATION_MAX_RETRIES = 0

    def always_down(params, ctx):
        raise clients.TransientError("Slack returned 503")

    monkeypatch.setitem(auto_tasks.RUNNERS, "send_slack", always_down)
    r = rule(Trigger.TASK_CREATED, [{"type": "send_slack", "params": {"message": "hi"}}])
    services.create_task(manager, project=project, title="X")
    run = r.runs.get()
    assert run.status == AutomationRun.Status.FAILED
    assert "Gave up" in run.error


def test_permanent_failure_stops_immediately(manager, project):
    r = rule(Trigger.TASK_CREATED, [{"type": "send_slack", "params": {"message": "hi"}}])  # Slack not configured
    services.create_task(manager, project=project, title="X")
    run = r.runs.get()
    assert run.status == AutomationRun.Status.FAILED
    assert run.attempts == 1
    assert "Slack isn't switched on" in run.error


def test_backoff_grows_and_caps():
    assert [auto_tasks.backoff(n) for n in range(4)] == [30, 60, 120, 240]
    assert auto_tasks.backoff(20) == 1800


# --------------------------------------------------------------------------- Views


def _rule_post(**overrides):
    data = {
        "name": "Urgent bugs to Slack",
        "trigger_type": "task.created",
        "description": "",
        "is_active": "on",
        "conditions_json": json.dumps([{"field": "task.priority", "op": "equals", "value": "urgent"}]),
        "actions_json": json.dumps([{"type": "send_slack", "params": {"message": "{{ task.key }}"}}]),
    }
    data.update(overrides)
    return data


def test_create_rule_through_builder(client_for, manager):
    response = client_for(manager).post(reverse("automations:rule_create"), _rule_post())
    assert response.status_code == 302
    r = AutomationRule.objects.get()
    assert r.conditions == [{"field": "task.priority", "op": "equals", "value": "urgent"}]
    assert r.created_by == manager


@pytest.mark.parametrize(
    "override, message",
    [
        ({"actions_json": "[]"}, "Add at least one action"),
        ({"actions_json": json.dumps([{"type": "create_task", "params": {"project": "NOPE", "title": "x"}}])}, "no project with key NOPE"),
        ({"actions_json": json.dumps([{"type": "send_slack", "params": {"message": "{% if %}"}}])}, "template error"),
        ({"conditions_json": json.dumps([{"field": "repository", "op": "equals", "value": "x"}])}, "field this trigger doesn"),
        ({"conditions_json": "not json"}, "couldn"),
        ({"trigger_type": "github.issue_opened", "conditions_json": "[]",
          "actions_json": json.dumps([{"type": "change_status", "params": {"status": "done"}}])}, "isn&#x27;t linked"),
    ],
)
def test_rule_validation(client_for, manager, project, override, message):
    response = client_for(manager).post(reverse("automations:rule_create"), _rule_post(**override))
    assert response.status_code == 200
    assert message in response.content.decode()
    assert not AutomationRule.objects.exists()


def test_rule_pages_and_toggle(client_for, manager, project, htmx):
    r = rule(Trigger.TASK_CREATED, [{"type": "send_slack", "params": {"message": "hi"}}],
             [{"field": "task.priority", "op": "equals", "value": "urgent"}], name="Urgent alert")
    c = client_for(manager)
    html = c.get(reverse("automations:rule_list")).content.decode()
    assert "Urgent alert" in html and "Priority is Urgent" in html and "Post to Slack" in html
    assert c.get(reverse("automations:rule_edit", args=[r.pk])).status_code == 200
    c.post(reverse("automations:rule_toggle", args=[r.pk]), **htmx)
    r.refresh_from_db()
    assert not r.is_active


def test_run_history_and_retry(client_for, manager, project, htmx):
    r = rule(Trigger.TASK_CREATED, [{"type": "send_slack", "params": {"message": "hi"}}])
    services.create_task(manager, project=project, title="X")
    run = r.runs.get()
    c = client_for(manager)
    assert "Failed" in c.get(reverse("automations:run_list") + "?status=problems").content.decode()
    detail = c.get(reverse("automations:run_detail", args=[run.pk])).content.decode()
    assert "Slack isn" in detail and "LCE-1" in detail
    assert c.post(reverse("automations:run_retry", args=[run.pk]), **htmx).status_code == 204
    run.refresh_from_db()
    assert run.status == "failed" and run.attempts == 1  # retried, and failed again for the same reason


def test_staff_cannot_manage_automations(client_for, staff):
    assert client_for(staff).get(reverse("automations:rule_list")).status_code == 403
