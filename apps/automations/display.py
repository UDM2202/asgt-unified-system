"""Plain-language summaries of rules and runs for the UI."""

from apps.tasks.models import Task

from .actions import ACTIONS
from .engine import FIELDS, OPERATORS, NO_VALUE_OPS


def _value_label(kind, value):
    if kind == "status":
        return ", ".join(dict(Task.Status.choices).get(v.strip(), v) for v in value.split(","))
    if kind == "priority":
        return ", ".join(dict(Task.Priority.choices).get(v.strip(), v) for v in value.split(","))
    if kind == "user":
        return f"@{value}"
    if kind == "product":
        from apps.products.models import Product

        names = dict(Product.objects.values_list("slug", "name"))
        return ", ".join(names.get(v.strip(), v) for v in value.split(","))
    return value


def describe_condition(trigger, c):
    meta = {path: (label, kind) for path, label, kind in FIELDS.get(trigger, [])}
    label, kind = meta.get(c.get("field"), (c.get("field"), "text"))
    op = OPERATORS.get(c.get("op"), c.get("op"))
    if c.get("op") in NO_VALUE_OPS:
        return f"{label} {op}"
    return f"{label} {op} {_value_label(kind, str(c.get('value', '')))}"


def describe_action(a):
    action = ACTIONS.get(a.get("type"))
    if action is None:
        return a.get("type", "Unknown action")
    p = a.get("params") or {}
    if a["type"] == "create_task":
        return f"Create a task in {p.get('project')}"
    if a["type"] == "change_status":
        return f"Move the task to {dict(Task.Status.choices).get(p.get('status'), p.get('status'))}"
    if a["type"] == "assign_user":
        return f"Assign the task to @{p.get('assignee')}"
    if a["type"] == "send_slack":
        return f"Post to Slack{' in ' + p['channel'] if p.get('channel') else ''}"
    if a["type"] == "send_whatsapp":
        return f"Send WhatsApp to {p.get('to')}"
    if a["type"] == "send_email":
        return f"Email {p.get('to')}"
    return action.label


def describe_event(event):
    p = event.payload
    if p.get("key"):
        return f"{p['key']} {p.get('title', '')}".strip()
    if p.get("repository"):
        return f"{p['repository']}#{p.get('number', '')} {p.get('title', '')}".strip()
    return event.type
