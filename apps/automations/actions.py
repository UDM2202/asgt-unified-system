"""What a rule can do. Each action declares its parameters (for the builder and validation) and a
`run(params, ctx)` that returns a JSON-safe dict describing what happened.

Actions raise integrations.clients.TransientError for problems worth retrying and
PermanentError for everything else.
"""

import re
from dataclasses import dataclass, field

from django.core.exceptions import ValidationError
from django.core.validators import validate_email

from apps.accounts.models import User
from apps.integrations.clients import PermanentError, send_email_now, slack_client, whatsapp_client
from apps.tasks import services
from apps.tasks.models import Project, Task

from .engine import render, template_error

PHONE_RE = re.compile(r"^\+?[1-9]\d{7,14}$")


@dataclass
class Param:
    name: str
    label: str
    kind: str = "text"  # text | template | longtemplate | status | priority | project | user | recipient | choice
    required: bool = True
    help: str = ""
    choices: list = field(default_factory=list)


@dataclass
class Action:
    type: str
    label: str
    params: list
    needs_task: bool = False

    def validate(self, params):
        errors = []
        for p in self.params:
            value = (params.get(p.name) or "").strip() if isinstance(params.get(p.name, ""), str) else params.get(p.name)
            if p.required and not value:
                errors.append(f"{self.label}: {p.label} is required.")
                continue
            if not value:
                continue
            if p.kind in ("template", "longtemplate") and (err := template_error(value)):
                errors.append(f"{self.label}: {p.label} has a template error: {err}")
            if p.kind == "status" and value not in Task.Status.values:
                errors.append(f"{self.label}: unknown status “{value}”.")
            if p.kind == "priority" and value not in Task.Priority.values:
                errors.append(f"{self.label}: unknown priority “{value}”.")
            if p.kind == "project" and not Project.objects.filter(key=value).exists():
                errors.append(f"{self.label}: there's no project with key {value}.")
            if p.kind == "user" and not User.objects.filter(handle=value, is_active=True).exists():
                errors.append(f"{self.label}: no active person has the handle @{value}.")
            if p.kind == "choice" and value not in [c[0] for c in p.choices]:
                errors.append(f"{self.label}: {p.label} must be one of {', '.join(c[0] for c in p.choices)}.")
        return errors


# --------------------------------------------------------------------------- Helpers


def _target_tasks(ctx):
    """The task the event is about, or for GitHub events the tasks named in the PR/issue (e.g. LCE-12)."""
    if task := ctx.get("task"):
        return list(Task.objects.filter(pk=task["id"]).select_related("project__product"))
    keys = ctx.get("linked_task_keys") or []
    found = []
    for key in keys:
        project_key, _, number = key.rpartition("-")
        t = Task.objects.filter(project__key=project_key, number=int(number)).select_related("project__product").first()
        if t:
            found.append(t)
    return found


def _recipient_emails(value, ctx):
    value = render(value, ctx)
    task = ctx.get("task") or {}
    out = []
    for part in [p.strip() for p in value.split(",") if p.strip()]:
        if part == "assignee":
            if task.get("assignee_email"):
                out.append(task["assignee_email"])
        elif part == "reporter":
            t = Task.objects.filter(pk=task.get("id")).select_related("reporter").first()
            if t and t.reporter:
                out.append(t.reporter.email)
        else:
            try:
                validate_email(part)
            except ValidationError:
                raise PermanentError(f"“{part}” isn't a valid email address.")
            out.append(part)
    if not out:
        raise PermanentError("No one to email: the task has no matching person and no address was given.")
    return out


def _recipient_phone(value, ctx):
    value = render(value, ctx).strip()
    if value == "assignee":
        task = ctx.get("task") or {}
        handle = task.get("assignee")
        user = User.objects.filter(handle=handle).first() if handle else None
        if not user or not user.phone:
            raise PermanentError("The assignee has no WhatsApp number on their profile.")
        value = user.phone
    number = re.sub(r"[\s()-]", "", value)
    if not PHONE_RE.match(number):
        raise PermanentError(f"“{value}” isn't a phone number in international format, like +2348012345678.")
    return number.lstrip("+")


# --------------------------------------------------------------------------- Runners


def run_create_task(params, ctx):
    project = Project.objects.filter(key=params["project"]).first()
    if project is None:
        raise PermanentError(f"Project {params['project']} no longer exists.")
    handle = params.get("assignee")
    assignee = User.objects.filter(handle=handle, is_active=True).first() if handle else None
    task = services.create_task(
        None,
        project=project,
        title=render(params["title"], ctx)[:200] or "Untitled task",
        description=render(params.get("description", ""), ctx),
        status=params.get("status") or Task.Status.TODO,
        priority=params.get("priority") or Task.Priority.MEDIUM,
        assignee=assignee,
        external_ref=(ctx.get("url") or "")[:255] if ctx.get("event", {}).get("type", "").startswith("github.") else "",
    )
    return {"task": task.key, "url": task.get_absolute_url()}


def run_change_status(params, ctx):
    tasks = _target_tasks(ctx)
    if not tasks:
        return {"changed": [], "note": "No task to update."}
    changed = []
    for t in tasks:
        _, diff = services.update_task(None, t, status=params["status"])
        if diff:
            changed.append(t.key)
    return {"changed": changed, "status": params["status"]}


def run_assign_user(params, ctx):
    user = User.objects.filter(handle=params["assignee"], is_active=True).first()
    if user is None:
        raise PermanentError(f"@{params['assignee']} isn't an active person.")
    tasks = _target_tasks(ctx)
    for t in tasks:
        services.update_task(None, t, assignee=user)
    return {"assigned": [t.key for t in tasks], "to": user.handle}


def run_send_slack(params, ctx):
    text = render(params["message"], ctx)
    return slack_client().send(text, channel=(params.get("channel") or "").strip() or None)


def run_send_whatsapp(params, ctx):
    client = whatsapp_client()
    to = _recipient_phone(params["to"], ctx)
    if params.get("mode") == "template":
        values = [render(v.strip(), ctx) for v in (params.get("template_params") or "").split("|") if v.strip()]
        return client.send_template(to, params["template_name"], params.get("language") or "en", values)
    return client.send_text(to, render(params["message"], ctx))


def run_send_email(params, ctx):
    return send_email_now(
        _recipient_emails(params["to"], ctx), render(params["subject"], ctx)[:200], render(params["body"], ctx)
    )


ACTIONS = {
    a.type: a
    for a in [
        Action(
            "create_task",
            "Create a task",
            [
                Param("project", "Project", "project"),
                Param("title", "Title", "template", help="You can use values like {{ title }} or {{ task.key }}."),
                Param("description", "Description", "longtemplate", required=False),
                Param("status", "Status", "status", required=False),
                Param("priority", "Priority", "priority", required=False),
                Param("assignee", "Assignee", "user", required=False),
            ],
        ),
        Action("change_status", "Change task status", [Param("status", "New status", "status")], needs_task=True),
        Action("assign_user", "Assign the task", [Param("assignee", "Assign to", "user")], needs_task=True),
        Action(
            "send_slack",
            "Send a Slack message",
            [
                Param("channel", "Channel", required=False, help="Leave empty to use the default channel."),
                Param("message", "Message", "longtemplate"),
            ],
        ),
        Action(
            "send_whatsapp",
            "Send a WhatsApp message",
            [
                Param("to", "To", "recipient", help="“assignee”, or a number like +2348012345678."),
                Param("mode", "Message type", "choice", required=False, choices=[("text", "Text"), ("template", "Approved template")]),
                Param("message", "Message", "longtemplate", required=False),
                Param("template_name", "Template name", required=False),
                Param("language", "Template language", required=False, help="For example en or en_US."),
                Param("template_params", "Template values", "template", required=False, help="Separate values with |"),
            ],
        ),
        Action(
            "send_email",
            "Send an email",
            [
                Param("to", "To", "recipient", help="“assignee”, “reporter”, or addresses separated by commas."),
                Param("subject", "Subject", "template"),
                Param("body", "Body", "longtemplate"),
            ],
        ),
    ]
}

RUNNERS = {
    "create_task": run_create_task,
    "change_status": run_change_status,
    "assign_user": run_assign_user,
    "send_slack": run_send_slack,
    "send_whatsapp": run_send_whatsapp,
    "send_email": run_send_email,
}


def validate_actions(actions, trigger):
    from .models import Trigger

    errors = []
    if not actions:
        errors.append("Add at least one action.")
    for item in actions:
        action = ACTIONS.get(item.get("type"))
        if action is None:
            errors.append(f"Unknown action “{item.get('type')}”.")
            continue
        params = item.get("params") or {}
        errors += action.validate(params)
        if action.needs_task and trigger == Trigger.GITHUB_ISSUE_OPENED:
            errors.append(f"{action.label} needs a task, and a new GitHub issue isn't linked to one.")
        if item["type"] == "send_whatsapp":
            if params.get("mode") == "template" and not params.get("template_name"):
                errors.append("Send a WhatsApp message: add the template name.")
            if params.get("mode", "text") != "template" and not params.get("message"):
                errors.append("Send a WhatsApp message: write the message.")
    return errors
