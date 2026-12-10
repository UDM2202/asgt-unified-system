from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, Max, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.accounts.models import User
from apps.accounts.permissions import manager_required
from apps.core import audit
from apps.core.http import modal_done, with_toast
from apps.products.models import Product
from apps.tasks.models import Project, Task

from .actions import ACTIONS
from .display import describe_action, describe_condition, describe_event
from .engine import FIELDS, NO_VALUE_OPS, OPERATORS
from .forms import RuleForm
from .models import AutomationRule, AutomationRun, Trigger
from .tasks import retry_run

RULE_FIELDS = ["name", "description", "is_active", "trigger_type", "conditions", "actions"]

# Values a message template can use, per trigger (shown next to the builder).
TASK_VARS = ["task.key", "task.title", "task.url", "task.status_label", "task.priority_label", "task.assignee_name",
             "task.project_name", "task.product_name", "task.due_date"]
GITHUB_VARS = ["repository", "number", "title", "url", "author", "labels", "body"]
TEMPLATE_VARS = {
    Trigger.TASK_CREATED: TASK_VARS,
    Trigger.TASK_STATUS_CHANGED: ["from_status", "to_status", *TASK_VARS],
    Trigger.TASK_OVERDUE: ["days_overdue", *TASK_VARS],
    Trigger.GITHUB_ISSUE_OPENED: GITHUB_VARS,
    Trigger.GITHUB_PR_MERGED: [*GITHUB_VARS, "branch", "base_branch", "linked_task_keys"],
}


def _builder_meta():
    """Everything the rule builder script needs, serialised into the page with json_script."""
    return {
        "fields": {t: [{"path": p, "label": l, "kind": k} for p, l, k in f] for t, f in FIELDS.items()},
        "operators": OPERATORS,
        "noValueOps": sorted(NO_VALUE_OPS),
        "actions": {
            a.type: {
                "label": a.label,
                "params": [
                    {"name": p.name, "label": p.label, "kind": p.kind, "required": p.required, "help": p.help, "choices": p.choices}
                    for p in a.params
                ],
            }
            for a in ACTIONS.values()
        },
        "choices": {
            "status": Task.Status.choices,
            "priority": Task.Priority.choices,
            "product": [(p.slug, p.name) for p in Product.objects.all()],
            "project": [(p.key, f"{p.key} {p.name}") for p in Project.objects.exclude(status=Project.Status.ARCHIVED)],
            "user": [(u.handle, u.full_name) for u in User.objects.filter(is_active=True)],
        },
        "vars": TEMPLATE_VARS,
    }


@login_required
@manager_required
def rule_list(request):
    rules = AutomationRule.objects.annotate(
        run_count=Count("runs"),
        failed_count=Count("runs", filter=Q(runs__status=AutomationRun.Status.FAILED)),
        last_run=Max("runs__created_at"),
    ).order_by("-is_active", "name")
    for r in rules:
        r.condition_text = [describe_condition(r.trigger_type, c) for c in r.conditions]
        r.action_text = [describe_action(a) for a in r.actions]
    return render(request, "automations/rule_list.html", {"rules": rules, "nav_section": "automations"})


def _rule_form(request, rule=None):
    form = RuleForm(request.POST or None, instance=rule)
    if request.method == "POST" and form.is_valid():
        before = audit.snapshot(AutomationRule.objects.get(pk=rule.pk), RULE_FIELDS) if rule else None
        saved = form.save(commit=False)
        if not rule:
            saved.created_by = request.user
        saved.save()
        audit.record(request.user, "update" if rule else "create", saved, before, audit.snapshot(saved, RULE_FIELDS))
        messages.success(request, f"Rule “{saved.name}” saved")
        return redirect("automations:rule_list")
    return render(
        request,
        "automations/rule_form.html",
        {"form": form, "rule": rule, "meta": _builder_meta(), "nav_section": "automations"},
    )


@login_required
@manager_required
def rule_create(request):
    return _rule_form(request)


@login_required
@manager_required
def rule_edit(request, pk):
    return _rule_form(request, get_object_or_404(AutomationRule, pk=pk))


@login_required
@manager_required
@require_POST
def rule_toggle(request, pk):
    rule = get_object_or_404(AutomationRule, pk=pk)
    rule.is_active = not rule.is_active
    rule.save(update_fields=["is_active", "updated_at"])
    audit.record(request.user, "activate" if rule.is_active else "deactivate", rule, after={"is_active": rule.is_active})
    response = render(request, "automations/_toggle.html", {"rule": rule})
    return with_toast(response, f"“{rule.name}” turned {'on' if rule.is_active else 'off'}")


@login_required
@manager_required
@require_POST
def rule_delete(request, pk):
    rule = get_object_or_404(AutomationRule, pk=pk)
    audit.record(request.user, "delete", rule, before=audit.snapshot(rule, RULE_FIELDS))
    name = rule.name
    rule.delete()
    messages.success(request, f"Rule “{name}” deleted")
    return redirect("automations:rule_list")


@login_required
@manager_required
def run_list(request):
    runs = AutomationRun.objects.select_related("rule", "event")
    status = request.GET.get("status", "")
    rule_id = request.GET.get("rule", "")
    if status == "problems":
        runs = runs.filter(status__in=[AutomationRun.Status.FAILED, AutomationRun.Status.RETRYING])
    elif status in AutomationRun.Status.values:
        runs = runs.filter(status=status)
    if rule_id:
        runs = runs.filter(rule_id=rule_id)
    page = Paginator(runs, 50).get_page(request.GET.get("page"))
    for run in page.object_list:
        run.summary = describe_event(run.event)
    return render(
        request,
        "automations/run_list.html",
        {
            "page": page,
            "status": status,
            "rule_id": rule_id,
            "rules": AutomationRule.objects.order_by("name"),
            "statuses": AutomationRun.Status.choices,
            "nav_section": "automations",
        },
    )


@login_required
@manager_required
def run_detail(request, pk):
    run = get_object_or_404(AutomationRun.objects.select_related("rule", "event__actor", "event__product"), pk=pk)
    conditions = [
        {**c, "text": describe_condition(run.rule.trigger_type, c)} for c in run.result.get("conditions", [])
    ]
    results = run.result.get("actions", [])
    steps = []
    for index, action in enumerate(run.actions):
        outcome = results[index] if index < len(results) else {"status": "pending"}
        steps.append({"text": describe_action(action), "outcome": outcome})
    return render(
        request,
        "automations/run_detail.html",
        {"run": run, "conditions": conditions, "steps": steps, "summary": describe_event(run.event), "nav_section": "automations"},
    )


@login_required
@manager_required
@require_POST
def run_retry(request, pk):
    run = get_object_or_404(AutomationRun, pk=pk, status=AutomationRun.Status.FAILED)
    retry_run.delay(str(run.pk))
    return modal_done(request, "Retry queued. Actions that already worked won't run again.")
