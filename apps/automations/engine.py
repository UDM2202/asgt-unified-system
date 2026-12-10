"""Rule evaluation: build a context from an event, check conditions, render message templates."""

import re

from django.conf import settings
from django.template import Context, Engine, TemplateSyntaxError

from apps.tasks.models import Task

from .models import Trigger

TASK_KEY_RE = re.compile(r"\b([A-Z][A-Z0-9]{1,5}-\d+)\b")

# --------------------------------------------------------------------------- Fields per trigger
# (path, label, kind). kind drives the operators and value input the rule builder offers.

_TASK_FIELDS = [
    ("task.product", "Product", "product"),
    ("task.project", "Project", "project"),
    ("task.status", "Status", "status"),
    ("task.priority", "Priority", "priority"),
    ("task.assignee", "Assignee", "user"),
    ("task.labels", "Labels", "labels"),
    ("task.title", "Title", "text"),
]
_GITHUB_FIELDS = [
    ("repository", "Repository", "text"),
    ("title", "Title", "text"),
    ("author", "Author (GitHub username)", "text"),
    ("labels", "GitHub labels", "labels"),
    ("product", "Product (from repository mapping)", "product"),
]
FIELDS = {
    Trigger.TASK_CREATED: _TASK_FIELDS,
    Trigger.TASK_STATUS_CHANGED: [
        ("from_status", "Changed from", "status"),
        ("to_status", "Changed to", "status"),
        *_TASK_FIELDS,
    ],
    Trigger.TASK_OVERDUE: [("days_overdue", "Days overdue", "number"), *_TASK_FIELDS],
    Trigger.GITHUB_ISSUE_OPENED: _GITHUB_FIELDS,
    Trigger.GITHUB_PR_MERGED: [*_GITHUB_FIELDS, ("base_branch", "Merged into branch", "text")],
}

OPERATORS = {
    "equals": "is",
    "not_equals": "is not",
    "in": "is one of",
    "contains": "contains",
    "not_contains": "doesn't contain",
    "is_set": "is set",
    "is_not_set": "is empty",
    "gt": "is more than",
}
NO_VALUE_OPS = {"is_set", "is_not_set"}


def field_paths(trigger):
    return {path for path, _, _ in FIELDS.get(trigger, [])}


# --------------------------------------------------------------------------- Context


def task_context(task):
    return {
        "id": str(task.pk),
        "key": task.key,
        "title": task.title,
        "url": f"{settings.SITE_URL}{task.get_absolute_url()}",
        "status": task.status,
        "status_label": task.get_status_display(),
        "priority": task.priority,
        "priority_label": task.get_priority_display(),
        "project": task.project.key,
        "project_name": task.project.name,
        "product": task.project.product.slug,
        "product_name": task.project.product.name,
        "assignee": task.assignee.handle if task.assignee else "",
        "assignee_name": task.assignee.full_name if task.assignee else "",
        "assignee_email": task.assignee.email if task.assignee else "",
        "reporter_name": task.reporter.full_name if task.reporter else "",
        "due_date": task.due_date.isoformat() if task.due_date else "",
        "labels": [label.name for label in task.labels.all()],
    }


def build_context(event):
    """Everything a condition or message template can refer to."""
    payload = dict(event.payload)
    ctx = {
        **payload,
        "event": {"type": event.type, "at": event.created_at.isoformat(), "actor": str(event.actor or "")},
        "product": payload.get("product") or (event.product.slug if event.product_id else ""),
        "site_url": settings.SITE_URL,
    }
    if task_id := payload.get("task_id"):
        task = (
            Task.objects.select_related("project__product", "assignee", "reporter")
            .prefetch_related("labels")
            .filter(pk=task_id)
            .first()
        )
        if task:
            ctx["task"] = task_context(task)
    text = " ".join(str(payload.get(k, "")) for k in ("title", "body", "branch"))
    ctx["linked_task_keys"] = sorted(set(TASK_KEY_RE.findall(text)))
    return ctx


def resolve(ctx, path):
    value = ctx
    for part in path.split("."):
        if isinstance(value, dict):
            value = value.get(part)
        else:
            return None
    return value


# --------------------------------------------------------------------------- Conditions


def _norm(value):
    return str(value).strip().lower()


def check(condition, ctx):
    op, expected = condition.get("op"), condition.get("value", "")
    actual = resolve(ctx, condition.get("field", ""))
    if op == "is_set":
        return actual not in (None, "", [])
    if op == "is_not_set":
        return actual in (None, "", [])
    if actual is None:
        return False
    if isinstance(actual, list):
        items = {_norm(a) for a in actual}
        wanted = {_norm(v) for v in str(expected).split(",") if v.strip()}
        if op in ("contains", "equals", "in"):
            return bool(items & wanted)
        if op in ("not_contains", "not_equals"):
            return not (items & wanted)
        return False
    if op == "equals":
        return _norm(actual) == _norm(expected)
    if op == "not_equals":
        return _norm(actual) != _norm(expected)
    if op == "in":
        return _norm(actual) in {_norm(v) for v in str(expected).split(",")}
    if op == "contains":
        return _norm(expected) in _norm(actual)
    if op == "not_contains":
        return _norm(expected) not in _norm(actual)
    if op == "gt":
        try:
            return float(actual) > float(expected)
        except (TypeError, ValueError):
            return False
    return False


def evaluate(conditions, ctx):
    """All conditions must match. Returns (matched, details for the run log)."""
    details = [{**c, "actual": resolve(ctx, c.get("field", "")), "matched": check(c, ctx)} for c in conditions]
    return all(d["matched"] for d in details), details


# --------------------------------------------------------------------------- Templates

# A separate engine with autoescape off: messages are plain text, not HTML.
_engine = Engine(autoescape=False, debug=False)


def render(template, ctx):
    try:
        return _engine.from_string(template or "").render(Context(ctx, autoescape=False)).strip()
    except TemplateSyntaxError as exc:
        raise ValueError(f"Template error: {exc}") from exc


def template_error(template):
    try:
        _engine.from_string(template or "")
    except TemplateSyntaxError as exc:
        return str(exc)
    return None
